"""Preflight credential validation for ``agentic-app-bootstrap create-app`` (§R6 / SC4).

Before the orchestrator touches ANY external system (GitHub, Render),
:func:`run_preflight` verifies that every CLI login this run needs
is present and usable. A run with a stale or missing credential is refused *up front* —
nothing gets created, so the failure is structural (``retryable=False``
when the orchestrator turns it into a §R3 :class:`FailureEnvelope`).

Checks (each gated on the same opt-out flags the orchestrator honours):

  - ``--github`` (default on): ``gh`` binary present + ``gh auth status`` OK.
  - Deploy enabled (default on): ``render`` binary present +
    ``render whoami`` OK + ``render workspace current`` returns a workspace.
    With deploy disabled (``--no-deploy``), the Render checks do not run.
  - Python lock (every app): ``uv`` binary present, at
    :data:`agentic_app_bootstrap.bootstrap.uv.UV_MIN_VERSION` or newer.
    ``create-app`` runs ``uv lock`` before the first push.
  - Frontend (an app with the Expo client): ``pnpm`` binary present, at
    the major that the generated Dockerfile and CI use. ``create-app`` runs
    ``pnpm install --lockfile-only`` before the first push.

This module is pure validation — no side effects, no secret material read.
Binary presence uses :func:`shutil.which`; auth is a bounded
``subprocess.run`` (mirroring :mod:`agentic_app_bootstrap.bootstrap.render` /
:mod:`agentic_app_bootstrap.bootstrap.github`: list argv, ``capture_output``,
``text``, ``timeout``, never ``shell=True``, no ``check=True``).

Distinct ``error_code`` per failure class so agent callers (and the
CLI's ``--preflight`` flag) can branch:

  - ``PREFLIGHT_GH_MISSING`` / ``PREFLIGHT_GH_AUTH_FAILED``
  - ``PREFLIGHT_UV_MISSING`` / ``PREFLIGHT_UV_VERSION``
  - ``PREFLIGHT_PNPM_MISSING`` / ``PREFLIGHT_PNPM_VERSION``
  - ``RENDER_CLI_MISSING`` / ``RENDER_AUTH_FAILED`` (and any other
    :mod:`agentic_app_bootstrap.bootstrap.render` code, passed through unchanged)

Exit codes mirror §R4: ``2`` (auth) for login failures, ``5``
(misconfig) for a missing binary or workspace.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

from agentic_app_bootstrap.bootstrap import pnpm, render, uv

#: Bounded timeout for the auth-status subprocess calls (seconds). These are
#: local metadata reads for ``gh`` / ``render`` — a few seconds is plenty.
DEFAULT_TIMEOUT = 15

#: §R4 exit-code classes reused here.
EXIT_AUTH = 2
EXIT_MISCONFIG = 5



def _pass() -> dict[str, Any]:
    # Fix 13: use ``status == "success"`` — the SAME value the create-app
    # success/failure contract uses everywhere else — not an off-schema third
    # value ("passed"). Callers (the CLI `--preflight` emit, agent callers)
    # branch on the `success|failed` pair; a stray "passed" broke that contract.
    return {"status": "success", "checkpoint": "preflight"}


def _fail(*, error_code: str, exit_code: int, message: str) -> dict[str, Any]:
    """Structured preflight failure — the orchestrator maps this onto a §R3
    ``FailureEnvelope`` via ``_fail(..., retryable=False)``."""
    return {
        "status": "failed",
        "checkpoint": "preflight",
        "error_code": error_code,
        "exit_code": exit_code,
        "error_message": message,
    }


def _render_fail(res: dict[str, Any]) -> dict[str, Any]:
    """Map a :mod:`agentic_app_bootstrap.bootstrap.render` failure onto a preflight
    failure. The Render ``error_code`` passes through unchanged."""
    code = res.get("error_code", "RENDER_CLI_ERROR")
    return _fail(
        error_code=code,
        exit_code=EXIT_AUTH if code == "RENDER_AUTH_FAILED" else EXIT_MISCONFIG,
        message=res.get("error_message", "Render CLI check failed"),
    )


def _auth_ok(argv: list[str], *, timeout: int) -> tuple[bool, str]:
    """Run an auth-status command; return ``(ok, detail)``.

    A non-zero exit, a timeout, or a missing binary at exec time all count
    as "not authenticated" — the point of preflight is to refuse the run,
    not to distinguish transient CLI hiccups here.
    """
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"{argv[0]} auth check timed out after {timeout}s"
    except OSError as exc:  # binary vanished between which() and run()
        return False, f"{argv[0]} could not be executed: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return False, detail or f"{argv[0]} reported not authenticated"
    return True, ""


def run_preflight(
    *,
    with_deploy: bool = True,
    with_github: bool = True,
    with_frontend: bool = False,
    with_uv: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Validate every CLI login that this run needs.

    Returns ``{"status": "success", ...}`` if everything the run will use is
    present and usable, otherwise a structured failure dict (see module
    docstring for ``error_code`` values). No external resource is created
    and no secret is decrypted — this is pure validation.

    With deploy enabled, the success dict also carries
    ``render_workspace_id`` and ``render_workspace_name`` (the active
    workspace the Blueprint is validated against).

    Args:
      with_deploy: When False (``--no-deploy``), skip the Render checks.
      with_github: When False (``--no-github``), skip the gh binary + auth
        checks.
      with_frontend: When True (the app has the Expo client), require the
        ``pnpm`` binary. The default is False so that a caller that does not
        say skips the check; the orchestrator and the CLI pass it.
      with_uv: When True, require ``uv`` for the ``uv lock`` step. Every app
        has a Python backend, so the orchestrator and the CLI always pass
        True. The default is False for the same reason as ``with_frontend``.
      timeout: Per-subprocess auth-check timeout in seconds.
    """
    # --- uv and pnpm: binaries for the lock steps ----------------------
    # Checked first: they are local and fast, and a missing tool is the most
    # likely failure for a new builder.
    if with_uv:
        uv_res = uv.check_uv()
        if uv_res is not None:
            return _fail(
                error_code=uv_res["error_code"],
                exit_code=uv_res["exit_code"],
                message=uv_res["error_message"],
            )

    if with_frontend:
        pnpm_res = pnpm.check_pnpm()
        if pnpm_res is not None:
            return _fail(
                error_code=pnpm_res["error_code"],
                exit_code=pnpm_res["exit_code"],
                message=pnpm_res["error_message"],
            )

    # --- GitHub: binary + auth ---------------------------------------
    if with_github:
        if shutil.which("gh") is None:
            return _fail(
                error_code="PREFLIGHT_GH_MISSING",
                exit_code=EXIT_MISCONFIG,
                message="`gh` binary not found on PATH (install the GitHub CLI).",
            )
        ok, detail = _auth_ok(["gh", "auth", "status"], timeout=timeout)
        if not ok:
            return _fail(
                error_code="PREFLIGHT_GH_AUTH_FAILED",
                exit_code=EXIT_AUTH,
                message=f"`gh auth status` failed — run `gh auth login`. {detail}".strip(),
            )

    # --- Render: binary + login + active workspace -------------------
    render_workspace: dict[str, Any] = {}
    if with_deploy:
        if shutil.which("render") is None:
            return _fail(
                error_code="RENDER_CLI_MISSING",
                exit_code=EXIT_MISCONFIG,
                message="`render` binary not found on PATH (install the Render CLI).",
            )
        who = render.whoami(timeout=timeout)
        if who.get("status") != "success":
            return _render_fail(who)
        ws = render.workspace_current(timeout=timeout)
        if ws.get("status") != "success":
            return _render_fail(ws)
        render_workspace = {
            "render_workspace_id": ws["workspace_id"],
            "render_workspace_name": ws["workspace_name"],
        }

    return {**_pass(), **render_workspace}
