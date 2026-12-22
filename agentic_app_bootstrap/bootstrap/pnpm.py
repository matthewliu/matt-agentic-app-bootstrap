"""Write the generated app's ``pnpm-lock.yaml`` before the first push.

The generated Dockerfile and CI install with ``pnpm install --frozen-lockfile``
when the repo has a lockfile. ``create-app`` writes the lockfile right after
it renders the template, so the first Render build and the first CI run
install the same versions as the builder's later local ``pnpm install``.

``pnpm install --lockfile-only`` resolves versions from the npm registry and
writes only ``pnpm-lock.yaml``. It downloads no packages into
``node_modules`` and runs no package scripts.

The Dockerfile and CI use pnpm major :data:`PNPM_MAJOR`. A lockfile that
another major writes can fail their frozen install, so preflight requires
the same major. ``tests/contract`` keeps the three values equal.

Subprocess rules match :mod:`agentic_app_bootstrap.bootstrap.render`: list
argv, ``capture_output``, ``text``, a bounded ``timeout``, never
``shell=True``, no ``check=True``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

#: The pnpm major of the generated Dockerfile (``pnpm@10``) and CI
#: (``pnpm/action-setup`` ``version: 10``).
PNPM_MAJOR = 10

#: Resolution of a new Expo workspace takes about a minute on a normal
#: connection. The bound stops a hung registry call.
DEFAULT_TIMEOUT = 600

#: Bound for ``pnpm --version``.
VERSION_TIMEOUT = 30

#: §R4 exit-code classes.
EXIT_PROVISIONING = 3
EXIT_NETWORK = 4
EXIT_MISCONFIG = 5

INSTALL_HINT = (
    f"Install pnpm {PNPM_MAJOR} with `corepack enable pnpm && corepack prepare "
    f"pnpm@{PNPM_MAJOR} --activate`, or `npm install -g pnpm@{PNPM_MAJOR}`. "
    "To make an app without the Expo frontend, pass --no-frontend."
)


def _fail(*, error_code: str, exit_code: int, message: str, retryable: bool) -> dict[str, Any]:
    return {
        "status": "failed",
        "error_code": error_code,
        "exit_code": exit_code,
        "error_message": message,
        "retryable": retryable,
    }


def check_pnpm(*, timeout: int = VERSION_TIMEOUT) -> dict[str, Any] | None:
    """Return ``None`` when pnpm :data:`PNPM_MAJOR` is on PATH.

    Otherwise return a failure dict with ``error_code``
    ``PREFLIGHT_PNPM_MISSING`` or ``PREFLIGHT_PNPM_VERSION``.
    """
    if shutil.which("pnpm") is None:
        return _fail(
            error_code="PREFLIGHT_PNPM_MISSING",
            exit_code=EXIT_MISCONFIG,
            message=(
                "`pnpm` not found on PATH. The Expo frontend needs pnpm, and "
                "create-app uses it to write pnpm-lock.yaml before the first "
                f"push. {INSTALL_HINT}"
            ),
            retryable=False,
        )
    try:
        result = subprocess.run(
            ["pnpm", "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        version = (result.stdout or "").strip() if result.returncode == 0 else ""
    except (subprocess.TimeoutExpired, OSError):
        version = ""
    major = version.split(".", 1)[0]
    if major != str(PNPM_MAJOR):
        found = f"pnpm {version}" if version else "a pnpm that did not report its version"
        return _fail(
            error_code="PREFLIGHT_PNPM_VERSION",
            exit_code=EXIT_MISCONFIG,
            message=(
                f"create-app needs pnpm {PNPM_MAJOR}, the version that the app's "
                f"Dockerfile and CI use. Found {found}. {INSTALL_HINT}"
            ),
            retryable=False,
        )
    return None


def write_lockfile(app_dir: Path, *, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Run ``pnpm install --lockfile-only`` in ``app_dir``.

    Returns ``{"status": "success", "path": ...}`` when ``pnpm-lock.yaml``
    exists afterwards. Otherwise returns a failure dict with ``error_code``
    ``PNPM_LOCKFILE_FAILED``. A timeout or a pnpm error is retryable: the
    usual cause is the network or the registry, and ``--resume`` runs the
    step again.
    """
    try:
        result = subprocess.run(
            ["pnpm", "install", "--lockfile-only"],
            cwd=str(app_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return _fail(
            error_code="PNPM_LOCKFILE_FAILED",
            exit_code=EXIT_NETWORK,
            message=(
                f"`pnpm install --lockfile-only` timed out after {timeout}s. "
                "Check the network, then run the same command with --resume."
            ),
            retryable=True,
        )
    except OSError as exc:
        return _fail(
            error_code="PNPM_LOCKFILE_FAILED",
            exit_code=EXIT_MISCONFIG,
            message=f"`pnpm` could not be executed: {exc}",
            retryable=True,
        )
    lockfile = Path(app_dir) / "pnpm-lock.yaml"
    if result.returncode != 0 or not lockfile.is_file():
        # Keep the end of the output: pnpm prints the error last.
        detail = (result.stderr or result.stdout or "").strip()[-800:]
        return _fail(
            error_code="PNPM_LOCKFILE_FAILED",
            exit_code=EXIT_PROVISIONING,
            message=(
                "`pnpm install --lockfile-only` did not write pnpm-lock.yaml "
                f"(exit {result.returncode}). Fix the cause, then run the same "
                f"command with --resume. {detail}"
            ).strip(),
            retryable=True,
        )
    return {"status": "success", "path": str(lockfile)}
