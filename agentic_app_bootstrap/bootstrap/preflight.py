"""Preflight credential validation for ``agentic-app-bootstrap create-app`` (§R6 / SC4).

Before the orchestrator touches ANY external system (GitHub, Render,
Railway), :func:`run_preflight` verifies that every CLI login this run needs
is present and usable. A run with a stale or missing credential is refused *up front* —
nothing gets created, so the failure is structural (``retryable=False``
when the orchestrator turns it into a §R3 :class:`FailureEnvelope`).

Checks (each gated on the same opt-out flags the orchestrator honours):

  - ``--github`` (default on): ``gh`` binary present + ``gh auth status`` OK.
  - ``--railway`` (default on, Railway target only): ``railway`` binary
    present + ``railway whoami`` OK. The ``railway login`` session is the
    only Railway credential: no ``RAILWAY_API_TOKEN`` is needed. When the
    account has more than one workspace, ``--railway-workspace`` is required.
  - Render target with deploy enabled: ``render`` binary present +
    ``render whoami`` OK + ``render workspace current`` returns a workspace.
    The Railway checks are skipped for this target. With deploy disabled,
    neither the Render nor the Railway checks run.

This module is pure validation — no side effects, no secret material read.
Binary presence uses :func:`shutil.which`; auth is a bounded
``subprocess.run`` (mirroring :mod:`agentic_app_bootstrap.bootstrap.railway` /
:mod:`agentic_app_bootstrap.bootstrap.github`: list argv, ``capture_output``,
``text``, ``timeout``, never ``shell=True``, no ``check=True``).

Distinct ``error_code`` per failure class so agent callers (and the
CLI's ``--preflight`` flag) can branch:

  - ``PREFLIGHT_GH_MISSING`` / ``PREFLIGHT_GH_AUTH_FAILED``
  - ``PREFLIGHT_RAILWAY_MISSING`` / ``PREFLIGHT_RAILWAY_AUTH_FAILED``
  - ``PREFLIGHT_RAILWAY_WORKSPACE_REQUIRED``
  - ``RENDER_CLI_MISSING`` / ``RENDER_AUTH_FAILED`` (and any other
    :mod:`agentic_app_bootstrap.bootstrap.render` code, passed through unchanged)

Exit codes mirror §R4: ``2`` (auth) for login failures, ``5``
(misconfig) for a missing binary or workspace.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Literal

from agentic_app_bootstrap.bootstrap import railway, render

#: Bounded timeout for the auth-status subprocess calls (seconds). These are
#: local metadata reads for ``gh`` / ``railway`` — a few seconds is plenty.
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


def _auth_ok(
    argv: list[str], *, timeout: int, env: dict[str, str] | None = None
) -> tuple[bool, str]:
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
            env=env,
        )
    except subprocess.TimeoutExpired:
        return False, f"{argv[0]} auth check timed out after {timeout}s"
    except OSError as exc:  # binary vanished between which() and run()
        return False, f"{argv[0]} could not be executed: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return False, detail or f"{argv[0]} reported not authenticated"
    return True, ""


def _railway_workspace_names(*, timeout: int) -> list[str] | None:
    """Names of the workspaces that ``railway whoami --json`` reports.

    Returns ``None`` when the list cannot be read (a failed call or an output
    shape this code does not know). Preflight then does not block the run:
    ``railway init`` reports its own error later.
    """
    try:
        result = subprocess.run(
            ["railway", "whoami", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=railway.railway_env(),
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    workspaces = data.get("workspaces") if isinstance(data, dict) else None
    if not isinstance(workspaces, list):
        return None
    names: list[str] = []
    for ws in workspaces:
        if isinstance(ws, dict):
            name, ws_id = ws.get("name"), ws.get("id")
            names.append(f"{name} ({ws_id})" if name and ws_id else str(name or ws_id or "?"))
    return names


def run_preflight(
    *,
    deploy_target: Literal["railway", "render"] = "railway",
    with_deploy: bool = True,
    with_railway: bool = True,
    railway_workspace: str | None = None,
    railway_project_known: bool = False,
    with_github: bool = True,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Validate every CLI login that this run needs.

    Returns ``{"status": "success", ...}`` if everything the run will use is
    present and usable, otherwise a structured failure dict (see module
    docstring for ``error_code`` values). No external resource is created
    and no secret is decrypted — this is pure validation.

    For the Render target with deploy enabled, the success dict also carries
    ``render_workspace_id`` and ``render_workspace_name`` (the active
    workspace the Blueprint is validated against).

    Args:
      deploy_target: ``"railway"`` (default, so existing callers keep the
        Railway checks) or ``"render"``.
      with_deploy: Render target only. When False, skip the Render checks.
        The Railway target ignores it and uses ``with_railway``.
      with_railway: Railway target only. When False (``--no-railway``), skip
        the railway binary, auth, and workspace checks.
      railway_workspace: The ``--railway-workspace`` value. When it is empty
        and the logged-in account has more than one workspace, preflight
        fails, because a non-interactive ``railway init`` cannot pick one.
      railway_project_known: True on a ``--resume`` whose state already has
        the Railway project. No ``railway init`` runs, so no workspace is
        needed and the workspace check is skipped.
      with_github: When False (``--no-github``), skip the gh binary + auth
        checks.
      timeout: Per-subprocess auth-check timeout in seconds.
    """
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
    if deploy_target == "render" and with_deploy:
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

    # --- Railway: binary + login + workspace --------------------------
    # The `railway login` session is the credential, as `gh` and `render`
    # logins are. Token env vars are removed from every `railway` call
    # (railway.railway_env), so an exported token cannot replace the login.
    if deploy_target != "render" and with_railway:
        if shutil.which("railway") is None:
            return _fail(
                error_code="PREFLIGHT_RAILWAY_MISSING",
                exit_code=EXIT_MISCONFIG,
                message="`railway` binary not found on PATH (install the Railway CLI).",
            )
        ok, detail = _auth_ok(
            ["railway", "whoami"], timeout=timeout, env=railway.railway_env()
        )
        if not ok:
            return _fail(
                error_code="PREFLIGHT_RAILWAY_AUTH_FAILED",
                exit_code=EXIT_AUTH,
                message=f"`railway whoami` failed — run `railway login`. {detail}".strip(),
            )
        if not (railway_workspace or "").strip() and not railway_project_known:
            names = _railway_workspace_names(timeout=timeout)
            if names is not None and len(names) > 1:
                return _fail(
                    error_code="PREFLIGHT_RAILWAY_WORKSPACE_REQUIRED",
                    exit_code=EXIT_MISCONFIG,
                    message=(
                        "Your Railway account has more than one workspace. "
                        "Pass --railway-workspace with one of: "
                        + ", ".join(names)
                    ),
                )

    return {**_pass(), **render_workspace}
