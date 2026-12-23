"""Write the generated app's ``uv.lock`` before the first push.

The generated Dockerfile and CI install Python packages with
``uv sync --locked`` when the repo has ``uv.lock``. ``--locked`` stops the
install when ``uv.lock`` does not match ``pyproject.toml``. ``create-app``
writes the lock right after it renders the template, so the first Render
build and the first CI run install the versions that the builder tests
locally with ``uv sync``.

``uv lock`` resolves versions from the package index and writes only
``uv.lock``. It creates no virtual environment and installs no package.

The Dockerfile and CI pin uv :data:`UV_VERSION`. Newer uv releases read a
lock that an older uv wrote, so preflight requires only a floor,
:data:`UV_MIN_VERSION`. ``tests/contract`` keeps the pins equal to
:data:`UV_VERSION` and the floor at or below it.

Subprocess rules match :mod:`agentic_app_bootstrap.bootstrap.pnpm`: list
argv, ``capture_output``, ``text``, a bounded ``timeout``, never
``shell=True``, no ``check=True``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

#: The uv version of the generated Dockerfile
#: (``ghcr.io/astral-sh/uv:<version>``) and CI (``astral-sh/setup-uv``
#: ``version:``).
UV_VERSION = "0.14.0"

#: The oldest uv that preflight accepts for ``uv lock``. It is the oldest
#: release this repo tests. It must not be newer than :data:`UV_VERSION`.
UV_MIN_VERSION = (0, 13, 0)

#: Resolution of a new app takes a few seconds on a normal connection. The
#: bound stops a hung index call.
DEFAULT_TIMEOUT = 300

#: Bound for ``uv --version``.
VERSION_TIMEOUT = 30

#: §R4 exit-code classes.
EXIT_PROVISIONING = 3
EXIT_NETWORK = 4
EXIT_MISCONFIG = 5

_MIN_TEXT = ".".join(str(part) for part in UV_MIN_VERSION)

INSTALL_HINT = (
    f"Install uv {_MIN_TEXT} or newer with `brew install uv` (or "
    "`brew upgrade uv`), or with the official installer: "
    "`curl -LsSf https://astral.sh/uv/install.sh | sh`. "
    "See https://docs.astral.sh/uv/getting-started/installation/."
)

_VERSION_RE = re.compile(r"\buv (\d+)\.(\d+)\.(\d+)")


def _fail(*, error_code: str, exit_code: int, message: str, retryable: bool) -> dict[str, Any]:
    return {
        "status": "failed",
        "error_code": error_code,
        "exit_code": exit_code,
        "error_message": message,
        "retryable": retryable,
    }


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Return ``(major, minor, patch)`` from ``uv --version`` output.

    ``uv --version`` prints, for example, ``uv 0.13.7 (Homebrew ...)``.
    Returns ``None`` when the text has no version.
    """
    match = _VERSION_RE.search(text or "")
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def check_uv(*, timeout: int = VERSION_TIMEOUT) -> dict[str, Any] | None:
    """Return ``None`` when uv :data:`UV_MIN_VERSION` or newer is on PATH.

    Otherwise return a failure dict with ``error_code``
    ``PREFLIGHT_UV_MISSING`` or ``PREFLIGHT_UV_VERSION``.
    """
    if shutil.which("uv") is None:
        return _fail(
            error_code="PREFLIGHT_UV_MISSING",
            exit_code=EXIT_MISCONFIG,
            message=(
                "`uv` not found on PATH. create-app uses uv to write uv.lock "
                "before the first push, and the app installs its Python "
                f"packages with uv. {INSTALL_HINT}"
            ),
            retryable=False,
        )
    try:
        result = subprocess.run(
            ["uv", "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (result.stdout or "").strip() if result.returncode == 0 else ""
    except (subprocess.TimeoutExpired, OSError):
        output = ""
    version = parse_version(output)
    if version is None or version < UV_MIN_VERSION:
        found = (
            "uv " + ".".join(str(part) for part in version)
            if version
            else "a uv that did not report its version"
        )
        return _fail(
            error_code="PREFLIGHT_UV_VERSION",
            exit_code=EXIT_MISCONFIG,
            message=f"create-app needs uv {_MIN_TEXT} or newer. Found {found}. {INSTALL_HINT}",
            retryable=False,
        )
    return None


def write_lockfile(app_dir: Path, *, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Run ``uv lock`` in ``app_dir``.

    Returns ``{"status": "success", "path": ...}`` when ``uv.lock`` exists
    afterwards. Otherwise returns a failure dict with ``error_code``
    ``UV_LOCKFILE_FAILED``. A timeout or a uv error is retryable: the usual
    cause is the network or the package index, and ``--resume`` runs the
    step again.
    """
    try:
        result = subprocess.run(
            ["uv", "lock"],
            cwd=str(app_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return _fail(
            error_code="UV_LOCKFILE_FAILED",
            exit_code=EXIT_NETWORK,
            message=(
                f"`uv lock` timed out after {timeout}s. "
                "Check the network, then run the same command with --resume."
            ),
            retryable=True,
        )
    except OSError as exc:
        return _fail(
            error_code="UV_LOCKFILE_FAILED",
            exit_code=EXIT_MISCONFIG,
            message=f"`uv` could not be executed: {exc}",
            retryable=True,
        )
    lockfile = Path(app_dir) / "uv.lock"
    if result.returncode != 0 or not lockfile.is_file():
        # Keep the end of the output: uv prints the error last.
        detail = (result.stderr or result.stdout or "").strip()[-800:]
        return _fail(
            error_code="UV_LOCKFILE_FAILED",
            exit_code=EXIT_PROVISIONING,
            message=(
                f"`uv lock` did not write uv.lock (exit {result.returncode}). "
                f"Fix the cause, then run the same command with --resume. {detail}"
            ).strip(),
            retryable=True,
        )
    return {"status": "success", "path": str(lockfile)}
