"""Bootstrap orchestrator — wires preflight → github → render/railway → template.

This module is the single integration seam for ``agentic-app-bootstrap create-app``.
Each external concern lives in its own sibling module
(:mod:`agentic_app_bootstrap.bootstrap.github`,
:mod:`agentic_app_bootstrap.bootstrap.render`,
:mod:`agentic_app_bootstrap.bootstrap.railway`,
:mod:`agentic_app_bootstrap.bootstrap.template`,
:mod:`agentic_app_bootstrap.bootstrap.state`); the orchestrator owns sequencing,
checkpoint persistence, resume logic, and the success/failure envelopes
agent callers read as a JSON contract.

Spec invariants enforced here:

- **§R5 slug validation:** ``orchestrate_create_app`` validates the slug
  against ``^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$`` *before any external call*
  and raises ``SystemExit(1)`` on a mismatch. The accompanying test
  (``tests/unit/test_bootstrap_orchestrator.py::
  test_invalid_slug_exits_one_before_external_calls``) mocks every external
  module and asserts that none of them fire.

- **§R14 idempotency + resume:** ``resume=True`` reads the on-disk
  ``BootstrapState`` and skips every step whose checkpoint is ``True``.
  Each external module is already idempotent (``gh repo create`` returns the
  existing URL on duplicate; Railway adopts a linked project); the
  orchestrator just avoids re-issuing API calls unnecessarily by consulting
  the checkpoint.

- **Sign-in:** every app uses Google sign-in. The orchestrator provisions no
  identity resource: the operator creates the Google OAuth client and sets
  its settings after the deploy. Logto sign-in was removed; a ``--resume``
  of a run that started with Logto fails with ``LOGTO_REMOVED``.

- **§R3 failure envelope:** on terminal failure, the orchestrator writes
  the partial-state file (so a future ``--resume`` knows where to pick up),
  builds the §R3-shaped failure envelope, and either ``return``s it (callers
  that pass ``raise_on_failure=False``) or raises ``SystemExit(exit_code)``
  after stashing the envelope on the exception's ``args``.

- **§R8 state file:** ``write_state`` is called after every successful
  step, ``delete_state`` after the full-success path completes. Partial
  failure leaves the state file in place for ``--resume``.

The public function is :func:`orchestrate_create_app`. It returns the
success envelope (R3 ``status: success`` shape) on success; on failure it
either returns a failure envelope (if ``raise_on_failure=False``) or raises
``SystemExit`` with the appropriate exit code.

The Typer CLI command is *not* in this module — it imports
:func:`orchestrate_create_app` and handles the JSON-vs-pretty rendering.
Keeping the orchestrator UI-free lets an agent caller call it directly from
Python in addition to spawning the subprocess.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Literal
from collections.abc import Callable

import yaml

from agentic_app_bootstrap.bootstrap import (
    github,
    preflight,
    railway,
    render,
    state,
    template,
    verify,
)
from agentic_app_bootstrap.bootstrap.state import BootstrapState
from agentic_app_bootstrap.output_schema import CURRENT_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: §R5 slug regex. Min 3, max 50 chars, lowercase alphanumeric + hyphen,
#: starts with a letter, cannot end with a hyphen. The first character must be
#: a letter because the template's validator requires it: the slug becomes the
#: Python package name (`123_notes` is not a valid one) and the app ID.
SLUG_REGEX = re.compile(r"^[a-z][a-z0-9-]{1,48}[a-z0-9]$")
SLUG_RULE = (
    "3 to 50 characters: lowercase letters, digits, and hyphens; "
    "start with a letter; do not end with a hyphen"
)

#: Checkpoint marker names. The orchestrator writes one of these into the
#: state file's ``checkpoints`` dict after each successful step so ``--resume``
#: knows what to skip.
STEP_GITHUB = "github"
STEP_RAILWAY = "railway"
STEP_POSTGRES = "postgres"
STEP_WIRING = "wiring"
STEP_TEMPLATE = "template"
STEP_GIT_COMMIT = "git_commit"
STEP_RAILWAY_DEPLOY = "railway_deploy"
STEP_VERIFY = "verify"
STEP_RENDER_VALIDATE = "render_validate"

STEP_LABELS = {
    STEP_GITHUB: "GitHub repository ready",
    STEP_RAILWAY: "Railway project and service ready",
    STEP_POSTGRES: "Railway Postgres provisioned",
    STEP_WIRING: "Production domain and CORS configured",
    STEP_TEMPLATE: "Application template rendered",
    STEP_GIT_COMMIT: "Initial Git commit prepared",
    STEP_RAILWAY_DEPLOY: "Railway deployment succeeded",
    STEP_VERIFY: "Deployment verification passed",
    STEP_RENDER_VALIDATE: "Render Blueprint validated (no Render resources created)",
}

#: Description used when ``--description`` is omitted or blank. It matches the
#: ``app_description`` default in ``templates/mini-app/copier.yml``. The CLI
#: always passes a value to Copier, so without this the app got an empty
#: description (pyproject ``description = ""`` and an empty ``main.py`` title).
DEFAULT_APP_DESCRIPTION = "A mini-app"

#: Render target: settings the operator sets on the service before sign-in
#: works. Names only; the values never pass through agentic-app-bootstrap.
RENDER_AUTH_REQUIRED_SETTINGS = (
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "AUTH_ALLOWED_EMAILS",
)

#: What the generated app does not support yet.
RENDER_AUTH_LIMITATIONS = (
    "Agents (the app CLI and MCP server) need an agent key; see the app README.",
)

#: Render target: the auth block's next step. No identity resource is provisioned.
RENDER_AUTH_NEXT_STEP = (
    "Sign-in uses Google and is not configured yet; every protected API route "
    "returns 503 until it is. 1) Apply the Blueprint and leave the Google "
    "values empty. 2) Read the service URL in the Render dashboard. 3) In "
    "Google Cloud Console, create an OAuth client (Web application) with the "
    "redirect URI <service URL>/auth/callback. 4) Set GOOGLE_CLIENT_ID, "
    "and GOOGLE_CLIENT_SECRET on the service. Set [auth].auth_allowed_emails in "
    "config/render.toml. Render generates SESSION_SECRET. See the app README."
)

#: Render target: the dashboard path that applies a Blueprint by hand.
RENDER_DASHBOARD_PATH = "New > Blueprint"

#: The last release with Logto sign-in. ``last-logto`` (2026-11-25) is older;
#: apps made after it need this one. The Copier validators in
#: ``templates/mini-app/copier.yml`` name the same tag: keep them equal.
FINAL_LOGTO_TAG = "logto-final"
LAST_LOGTO_HINT = (
    f"To keep using Logto, run agentic-app-bootstrap from the git tag "
    f"{FINAL_LOGTO_TAG}, the last release with Logto sign-in."
)
#: How to stop a run that this version cannot finish. The folder and the
#: state file hold the IDs of what the run created, so they go last.
_STOP_OLD_RUN = (
    f"Finish the run from the git tag {FINAL_LOGTO_TAG}. Or stop it: first "
    "delete what it created, then delete the app folder and its "
    ".bootstrap-state.json, and start a new run."
)
#: A ``--resume`` of a Logto run. The CLI and the orchestrator both refuse it
#: before preflight, a dry run, or any write, so the state file stays.
LOGTO_RESUME_MESSAGE = (
    "--resume refused: this run started with Logto sign-in, and this version "
    "has no Logto support. " + _STOP_OLD_RUN + " A Logto run can also have "
    "made applications in your Logto tenant: delete them in the Logto console."
)
#: A ``--resume`` of a static-dashboard run (refused like a Logto run).
STATIC_DASHBOARD_RESUME_MESSAGE = (
    "--resume refused: this run used the static-dashboard variant, which "
    "this version no longer has. " + _STOP_OLD_RUN
)
#: Bootstrap has no teardown command. docs/choosing-options.md gives the steps.
RAILWAY_MANUAL_DELETE_HINT = (
    "The Railway project can already exist. To delete it, follow "
    '"Delete a Railway app" in docs/choosing-options.md.'
)


def resume_refusal(
    recorded: state.BootstrapState, resume_path: Path
) -> tuple[str, str] | None:
    """Return ``(error_code, message)`` when this version cannot resume the run.

    A run that started with Logto sign-in (recorded, or an old Railway state
    file with no ``auth_provider``) gets ``LOGTO_REMOVED``. A static-dashboard
    run gets ``VARIANT_REMOVED``: resuming it as ``full`` would render a
    backend over a folder that has none. The CLI and the orchestrator call
    this before preflight, a dry run, or any write, so the state file stays.
    """
    if recorded.resolved_auth_provider != "google":
        code, message = "LOGTO_REMOVED", LOGTO_RESUME_MESSAGE
    elif recorded.variant == "static-dashboard":
        code, message = "VARIANT_REMOVED", STATIC_DASHBOARD_RESUME_MESSAGE
    else:
        return None
    if recorded.deploy_target == "railway":
        message += " " + RAILWAY_MANUAL_DELETE_HINT
    return code, f"{message} State file: {resume_path}."


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _default_output_dir() -> Path:
    """Use the same default directory as ``list-apps``."""
    return template.default_output_dir()


def default_state_path(slug: str, output_dir: Path | None) -> Path:
    """Return ``<output_dir>/<slug>/.bootstrap-state.json``.

    ``output_dir=None`` uses the same default directory as
    :func:`orchestrate_create_app`. This function computes the path only. It
    creates no directory.
    """
    base = Path(output_dir) if output_dir is not None else _default_output_dir()
    return base / slug / ".bootstrap-state.json"


def recorded_bootstrap_state(
    slug: str, output_dir: Path | None
) -> BootstrapState | None:
    """Read the original options for a resume without changing state."""

    if not isinstance(slug, str) or not SLUG_REGEX.match(slug):
        return None
    try:
        return state.read_state(default_state_path(slug, output_dir))
    except (OSError, state.StateFileCorrupt):
        return None


def _success_envelope(
    *,
    app_slug: str,
    variant: str,
    scaffolded_by: str,
    github_result: dict | None,
    railway_result: dict | None,
    railway_workspace: str | None,
    completed_steps: list[str],
    dry_run: bool = False,
    verify_summary: dict[str, Any] | None = None,
    deploy_target: Literal["railway", "render"] = "railway",
    render_block: dict[str, Any] | None = None,
    planned_steps: list[str] | None = None,
    file_config: bool = False,
    frontend: Literal["expo"] | None = None,
) -> dict[str, Any]:
    """Build the §A2/§R3 success envelope.

    Skipped sub-blocks are emitted as ``None`` (callers / JSON consumers
    treat absence vs null as equivalent; staying with explicit nulls keeps
    the shape stable across variants).

    ``verify_summary``, when present, records that verify checked health
    only (``auth_checked`` is always False).

    For Render, ``railway`` is ``None`` and ``render`` contains Blueprint details.
    The ``auth`` block lists the manual Google sign-in setup. The Render dry
    run includes the planned steps.
    """
    envelope: dict[str, Any] = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "status": "success",
        "app_slug": app_slug,
        "variant": variant,
        "scaffolded_by": scaffolded_by,
        "deploy_target": deploy_target,
        # ``expo`` (universal client in client/), or None when the app has
        # no frontend.
        "frontend": frontend,
        "completed_steps": completed_steps,
        "github": github_result,
        "railway": {
            "workspace": railway_workspace,
            **(railway_result or {}),
        }
        if railway_result
        else {"workspace": railway_workspace},
    }
    if deploy_target == "render":
        envelope["railway"] = None
        envelope["render"] = render_block
    envelope["auth"] = {
        "provider": "google_oidc",
        "status": "not_configured",
        "required_settings": list(RENDER_AUTH_REQUIRED_SETTINGS),
        "limitations": list(RENDER_AUTH_LIMITATIONS),
        "next_step": (
            RENDER_AUTH_NEXT_STEP if file_config else
            "Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, and AUTH_ALLOWED_EMAILS "
            "on the service. See the app README."
        ),
    }
    if file_config:
        envelope["auth"]["setting_locations"] = {
            "AUTH_ALLOWED_EMAILS": f"config/{deploy_target}.toml:[auth].auth_allowed_emails",
            "APP_BASE_URL": f"config/{deploy_target}.toml:[auth].app_base_url",
        }
    if deploy_target == "railway":
        envelope["auth"]["required_settings"].append("SESSION_SECRET")
        if file_config:
            envelope["auth"]["next_step"] = (
                "Set the Google credentials and SESSION_SECRET in Railway. "
                "Set the allowlist in config/railway.toml. See the app README."
            )
        else:
            envelope["auth"]["required_settings"].append("APP_BASE_URL")
            envelope["auth"]["next_step"] = (
                "Set up Google sign-in in the Railway service. See the app README."
            )
    if planned_steps is not None:
        envelope["planned_steps"] = planned_steps
    if verify_summary is not None:
        envelope["verify"] = verify_summary
    if dry_run:
        envelope["dry_run"] = True
    return envelope


def _failure_envelope(
    *,
    app_slug: str,
    checkpoint: str,
    exit_code: int,
    error_code: str,
    error_message: str,
    completed_steps: list[str],
    retryable: bool = True,
) -> dict[str, Any]:
    """Build the §R3 failure envelope.

    ``retryable`` (R8) defaults to True — transient failures resume cleanly.
    Structural failures (invalid slug/variant, corrupt state, a template that
    won't render into a working app) pass ``retryable=False`` so ``--resume``
    refuses to loop on a genuinely broken app.
    """
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "status": "failed",
        "app_slug": app_slug,
        "checkpoint": checkpoint,
        "exit_code": exit_code,
        "error_code": error_code,
        "error_message": error_message,
        "completed_steps": completed_steps,
        "retryable": retryable,
    }


def _frontend_conflict(
    frontend: str | None,
    *,
    has_frontend: bool,
    with_db: bool,
) -> str | None:
    """Return a usage error for the ``frontend`` choice, or None.

    ``frontend`` is the explicit ``--frontend`` value when one is given, else
    the resolved choice: ``expo`` for an app with a frontend, None without.
    """
    if frontend is None:
        return None
    if frontend != "expo":
        return (
            f"--frontend {frontend} is not available: the Vite frontend was removed. "
            "Every frontend is the Expo app. Remove --frontend. "
            "For an app without a frontend, also add --no-frontend."
        )
    if not has_frontend:
        return (
            f"--frontend {frontend} needs the full variant with a frontend. "
            "Remove --no-frontend and use the default --variant full, or remove --frontend."
        )
    if not with_db:
        return (
            "The frontend (the Expo app) needs a database for native sign-in. "
            "Remove --no-db, or add --no-frontend."
        )
    return None


def _fail(
    *,
    app_slug: str,
    checkpoint: str,
    exit_code: int,
    error_code: str,
    error_message: str,
    completed_steps: list[str],
    state_path: Path | None,
    state_obj: BootstrapState | None,
    raise_on_failure: bool,
    retryable: bool = True,
) -> dict[str, Any]:
    """Persist state, build envelope, and either return or SystemExit.

    The state file is written (or left as-is, if we got here pre-decrypt)
    so a future ``--resume`` knows the checkpoint.

    ``retryable`` (R8) defaults True (backward compatible). Pass
    ``retryable=False`` for structural failures a ``--resume`` can never
    recover from (invalid slug/variant, corrupt state, an un-renderable
    template) so the resume driver reports rather than loops.
    """
    if state_obj is not None and state_path is not None:
        # Update the last_completed_step + persist whatever checkpoints we got.
        state_obj.last_completed_step = completed_steps[-1] if completed_steps else None
        # R8 resume gate: record the retryability of THIS failure so a future
        # --resume can refuse to re-run a structurally-broken app instead of
        # looping. Only IDs/bools/short codes are persisted — entropy-gate safe.
        state_obj.last_failure_retryable = retryable
        state_obj.last_failure_code = error_code
        try:
            state.write_state(state_path, state_obj)
        except state.StateFileEntropyError:
            # Fix #9: the R8 entropy gate ("a secret is about to hit disk") must
            # abort loudly — never be swallowed by best-effort persistence.
            raise
        except Exception:  # noqa: BLE001 — best-effort persistence
            pass

    envelope = _failure_envelope(
        app_slug=app_slug,
        checkpoint=checkpoint,
        exit_code=exit_code,
        error_code=error_code,
        error_message=error_message,
        completed_steps=completed_steps,
        retryable=retryable,
    )
    if raise_on_failure:
        # Pre-stash the envelope on the exception so callers wrapping us
        # in try/except SystemExit can recover it.
        exc = SystemExit(exit_code)
        exc.envelope = envelope  # type: ignore[attr-defined]
        raise exc
    return envelope


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def resolve_railway_workspace(
    workspace: str | None, recorded: BootstrapState | None
) -> tuple[str | None, bool]:
    """Return ``(workspace, railway_project_known)`` for a run.

    The flag value is stripped, and blank means ``None``. A resume without the
    flag reuses the recorded workspace. ``railway_project_known`` is True when
    the recorded state already has the Railway project, so no ``railway init``
    runs and preflight needs no workspace (this also covers state files older
    than the workspace field). The CLI ``--preflight`` path and
    :func:`orchestrate_create_app` both call this, so they agree.
    """
    resolved = (workspace or "").strip() or None
    if resolved is None and recorded is not None:
        resolved = recorded.railway_workspace
    known = recorded is not None and bool(
        recorded.checkpoints.get(STEP_RAILWAY)
        or recorded.resource_ids.get("railway_project_id")
    )
    return resolved, known


def orchestrate_create_app(
    slug: str,
    *,
    variant: str = "full",
    description: str = "",
    with_db: bool = True,
    with_frontend: bool = True,
    with_railway: bool = True,
    with_github: bool = True,
    railway_workspace: str | None = None,
    resume: bool = False,
    dry_run: bool = False,
    scaffolded_by: Literal["agent", "manual"] = "manual",
    output_dir: Path | None = None,
    state_path: Path | None = None,
    template_dir: Path | None = None,
    raise_on_failure: bool = True,
    github_owner: str | None = None,
    progress: Callable[[str], None] | None = None,
    deploy_target: Literal["railway", "render"] = "railway",
    with_deploy: bool = True,
    frontend: Literal["expo"] | None = None,
) -> dict[str, Any]:
    """Scaffold + provision + deploy a new mini-app end-to-end.

    The function is UI-free: it returns a dict (the §R3 envelope) and lets
    the Typer command layer handle JSON-vs-Rich rendering. Every app uses
    Google sign-in; no identity resource is provisioned.

    Args:
      slug: Lowercase app slug. Validated against §R5 regex at function
        entry; invalid → ``SystemExit(1)`` before any external call.
      variant: ``full`` | ``lightweight-api``.
      description: One-line description (passed to ``gh repo create``
        and the Copier ``app_description`` variable). Blank or omitted
        gives ``DEFAULT_APP_DESCRIPTION``.
      with_db: Skip Postgres provisioning if False (template-level).
      with_frontend: Render the web frontend for the ``full`` variant.
      with_railway: ``--no-railway`` opt-out for local dev only.
      with_github: ``--no-github`` opt-out for local dev only.
      railway_workspace: Forwarded to ``railway init -w <workspace>``;
        ``None`` ⇒ Railway CLI default (preserves the manual path).
      resume: Read the existing state file at ``state_path`` and skip
        already-done steps.
      dry_run: Short-circuit BEFORE any external call. Returns a synthetic
        success envelope describing what *would* happen.
      scaffolded_by: §R18 — ``agent`` or ``manual``. Persisted in state file
        and surfaced in the result envelope so agent callers + list-apps
        can distinguish.
      output_dir: Where Copier renders the template. By default, use the
        checkout's parent for an editable install or the current directory for a wheel.
      state_path: Where the ``.bootstrap-state.json`` lives. ``None`` ⇒
        ``<output_dir>/<slug>/.bootstrap-state.json``.
      template_dir: Copier source. Defaults to the bundled or checkout template.
      raise_on_failure: True (default) ⇒ ``SystemExit(exit_code)`` on
        failure with the envelope stashed on the exception. False ⇒
        return the failure envelope dict.
      github_owner: ``gh`` owner for repo creation. ``None`` (default) uses
        ``GITHUB_USER``, then the account ``gh`` is logged in as. If both are
        unknown, the repo name has no owner and ``gh`` uses the logged-in
        account.
      progress: Optional callback for human-readable progress messages.
      deploy_target: KTD12. ``railway`` (default, so direct Python callers
        keep the Railway pipeline) or ``render``. The Render target skips
        every Railway step whatever ``with_railway`` says. Its order is
        preflight, template, Blueprint validation, then GitHub repo creation
        and push, so a failed validation leaves no GitHub repo behind (KTD2).
      with_deploy: Render target only. False skips the Render preflight
        checks and the Blueprint validation. ``render.yaml`` is still
        rendered. The Railway target ignores it and uses ``with_railway``.
      frontend: ``expo`` (universal client in ``client/``) or ``None``.
        Every frontend is the Expo app, so ``None`` gives the same result.
        Any other value fails: the Vite frontend was removed. Only the
        ``full`` variant with a frontend takes it. The frontend needs a
        database, so an app with ``with_db=False`` must pass
        ``with_frontend=False``. A ``--resume``
        of a run that rendered Vite fails.

    Returns:
      Success envelope (§R3 shape) on success, failure envelope on failure
      when ``raise_on_failure=False``.

    Raises:
      SystemExit: On any terminal failure when ``raise_on_failure=True``
        (default). The envelope is attached as ``.envelope`` on the
        exception for callers that wrap us.
    """
    # ------------------------------------------------------------------
    # Step 1: §R5 slug validation (no external calls yet)
    # ------------------------------------------------------------------
    if not isinstance(slug, str) or not SLUG_REGEX.match(slug):
        # Special-case: emit a quick failure envelope and exit. We don't
        # have a state file yet (slug is the directory key), so we can't
        # persist anything.
        envelope = _failure_envelope(
            app_slug=slug if isinstance(slug, str) else "",
            checkpoint="slug_validation",
            exit_code=1,
            error_code="INVALID_SLUG",
            error_message=(
                f"slug must match {SLUG_REGEX.pattern} ({SLUG_RULE}) (got {slug!r})"
            ),
            completed_steps=[],
            retryable=False,
        )
        if raise_on_failure:
            exc = SystemExit(1)
            exc.envelope = envelope  # type: ignore[attr-defined]
            raise exc
        return envelope

    # TOML basic strings cannot contain literal newlines. Normalize all
    # whitespace at the orchestration boundary before this value reaches
    # GitHub metadata or the generated pyproject.toml. A blank value takes
    # the template default, so GitHub and the app get the same description.
    description = " ".join(description.split()) or DEFAULT_APP_DESCRIPTION

    is_render = deploy_target == "render"
    # Normalized once: any value other than "render" takes the Railway path.
    target: Literal["railway", "render"] = "render" if is_render else "railway"
    if is_render:
        with_railway = False
    recorded_state = None
    if resume:
        resume_path = Path(state_path) if state_path is not None else default_state_path(
            slug, output_dir
        )
        try:
            recorded_state = state.read_state(resume_path)
        except (FileNotFoundError, state.StateFileCorrupt):
            pass  # The normal resume path reports these errors.
    # LOGTO_REMOVED / VARIANT_REMOVED: a run that started with Logto sign-in
    # or the static-dashboard variant cannot continue. This version has no
    # code for either, and switching the half-made app would leave old
    # resources and files behind. Refuse before the dry-run preview,
    # preflight, or any write, so the state file stays.
    refusal = resume_refusal(recorded_state, resume_path) if recorded_state else None
    if refusal is not None:
        return _fail(
            app_slug=slug,
            checkpoint="resume",
            exit_code=1,
            error_code=refusal[0],
            error_message=refusal[1],
            completed_steps=[k for k, v in recorded_state.checkpoints.items() if v],
            state_path=None,
            state_obj=None,
            raise_on_failure=raise_on_failure,
            retryable=False,
        )
    # Resolve the frontend before any external call or file write, and
    # before the dry-run preview, so a preview refuses what the real run
    # refuses. The resolved choice is checked, not only an explicit one: a
    # default Expo app with --no-db, or a resumed Expo run with --no-db, is
    # refused.
    recorded_frontend = recorded_state.resolved_frontend if recorded_state else None
    if recorded_frontend == "none" and frontend is None:
        # A plain --resume replays "no frontend". with_frontend is True by
        # default, so only an explicit --frontend asks for a change (refused below).
        with_frontend = False
    has_frontend = variant == "full" and with_frontend
    # Every frontend is the Expo app. An explicit value other than "expo"
    # is refused below (_frontend_conflict).
    selected_frontend: Literal["expo"] | None = "expo" if has_frontend else None
    # A resume must keep the first run's choice, including "no frontend".
    # Older state files (frontend None) record no "none"; they resolve to
    # Vite. Such a run resumes as no frontend only when --no-frontend is
    # given again and the app folder holds no Vite tree (`frontend/`): the
    # state cannot tell an old Vite run from an old backend-only run, but
    # the rendered folder can. A run that rendered Vite cannot resume: the
    # Vite frontend was removed.
    resumed_choice = selected_frontend or "none"
    legacy_backend_only = (
        recorded_state is not None
        and recorded_state.frontend is None
        and resumed_choice == "none"
        and not (resume_path.parent / "frontend").exists()
    )
    if recorded_frontend is not None and recorded_frontend != resumed_choice and not (
        legacy_backend_only
    ):
        if recorded_state.frontend is None:
            refusal = (
                "--resume refused: this run's state file is from an older "
                "version and records no frontend choice, so it is treated as "
                "a Vite run, which this version no longer has. If the first "
                "run used --no-frontend and its folder has no frontend/, "
                "resume with --no-frontend. Otherwise create a new app."
            )
        elif recorded_frontend == "vite":
            refusal = (
                "--resume refused: this run started with the Vite frontend, "
                "which this version no longer has. Create a new app."
            )
        else:
            started_with = (
                "--no-frontend" if recorded_frontend == "none"
                else "a frontend (the Expo app)"
            )
            refusal = f"--resume refused: this run started with {started_with}."
        if target == "railway" and recorded_state.frontend in (None, "vite"):
            refusal += " " + RAILWAY_MANUAL_DELETE_HINT
        return _fail(
            app_slug=slug,
            checkpoint="resume",
            exit_code=1,
            error_code="FRONTEND_MISMATCH",
            error_message=refusal,
            completed_steps=[k for k, v in recorded_state.checkpoints.items() if v],
            state_path=None,
            state_obj=None,
            raise_on_failure=raise_on_failure,
            retryable=False,
        )
    frontend_conflict = _frontend_conflict(
        frontend if frontend is not None else selected_frontend,
        has_frontend=has_frontend,
        with_db=with_db,
    )
    if frontend_conflict is not None:
        return _fail(
            app_slug=slug,
            checkpoint="flag_validation",
            exit_code=1,
            error_code="FRONTEND_CONFLICT",
            error_message=frontend_conflict,
            completed_steps=[],
            state_path=None,
            state_obj=None,
            raise_on_failure=raise_on_failure,
            retryable=False,
        )
    # New apps keep their non-secret settings in config/<target>.toml. A
    # resume of an app rendered before that option keeps env-var config.
    file_config = True
    if recorded_state and recorded_state.checkpoints.get(STEP_TEMPLATE):
        source_dir = Path(output_dir) if output_dir is not None else _default_output_dir()
        try:
            answers = yaml.safe_load((source_dir / slug / ".copier-answers.yml").read_text())
        except (OSError, yaml.YAMLError):
            answers = None
        file_config = isinstance(answers, dict) and answers.get("file_config") is True
    # A blank or padded --railway-workspace is normalized once, so preflight
    # and `railway init -w` see the same value. A resume that names no
    # workspace reuses the recorded one.
    railway_workspace, railway_project_known = resolve_railway_workspace(
        railway_workspace, recorded_state
    )

    # ------------------------------------------------------------------
    # Reject an unknown variant before the dry-run preview and preflight,
    # so a preview refuses what the real run refuses.
    # ------------------------------------------------------------------
    if variant not in template.VALID_VARIANTS:
        return _fail(
            app_slug=slug,
            checkpoint="variant_resolution",
            exit_code=1,
            error_code="INVALID_VARIANT",
            error_message=(
                f"unknown variant {variant!r}; expected one of "
                "full | lightweight-api"
            ),
            completed_steps=[],
            state_path=None,
            state_obj=None,
            raise_on_failure=raise_on_failure,
            retryable=False,
        )

    # ------------------------------------------------------------------
    # Step 0: dry-run short-circuit (before ANY external call)
    # ------------------------------------------------------------------
    if dry_run:
        planned: list[str] | None = None
        dry_render_block: dict[str, Any] | None = None
        if is_render:
            planned = ["preflight", STEP_TEMPLATE]
            if with_deploy:
                planned.append(STEP_RENDER_VALIDATE)
            if with_github:
                planned.extend([STEP_GITHUB, STEP_GIT_COMMIT])
            dry_render_block = {
                "workspace": None,
                "workspace_id": None,
                "blueprint_path": None,
                "validated": False,
                "status": "dry_run",
                "blueprint_url": None,
                "next_step": None,
            }
        return _success_envelope(
            app_slug=slug,
            variant=variant,
            scaffolded_by=scaffolded_by,
            github_result=None,
            railway_result=None,
            railway_workspace=railway_workspace,
            completed_steps=[],
            dry_run=True,
            deploy_target=target,
            render_block=dry_render_block,
            frontend=selected_frontend,
            planned_steps=planned,
            file_config=file_config,
        )

    # ------------------------------------------------------------------
    # Path defaulting. Compute the paths only: the directories are created
    # after preflight, so a failed preflight leaves nothing on disk.
    # ------------------------------------------------------------------
    if output_dir is None:
        # Sibling to the agentic-app-bootstrap checkout: <checkout parent>/<slug>
        output_dir = _default_output_dir()
    output_dir = Path(output_dir)
    # Railway links are directory-scoped. Provision from the target app
    # directory from the first Railway command onward so `railway init` never
    # links the agentic-app-bootstrap repo (or whichever directory invoked this CLI).
    app_dir = output_dir / slug

    if state_path is None:
        state_path = default_state_path(slug, output_dir)
    state_path = Path(state_path)

    # ------------------------------------------------------------------
    # Resume checks that run BEFORE preflight. Pass no state object so a
    # refusal does not rewrite the state file. (LOGTO_REMOVED is checked
    # earlier, before the dry-run preview.)
    #
    # KTD8: a resume must keep the target the run started with. The
    # checkpoints of one target mean nothing to the other. Check this BEFORE
    # preflight, which checks only the requested target's CLIs and would
    # otherwise hide this error behind an unrelated one.
    # ------------------------------------------------------------------
    if recorded_state is not None:
        if recorded_state.deploy_target != target:
            return _fail(
                app_slug=slug,
                checkpoint="resume",
                exit_code=1,
                error_code="DEPLOY_TARGET_MISMATCH",
                error_message=(
                    f"--resume refused: the state file at {state_path} is "
                    f"for deploy target '{recorded_state.deploy_target}', but this "
                    f"run asked for '{target}'. Resume with "
                    f"--deploy-target {recorded_state.deploy_target}, or delete "
                    "the state file and start a fresh run."
                ),
                completed_steps=[
                    k for k, v in recorded_state.checkpoints.items() if v
                ],
                state_path=None,
                state_obj=None,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )

    # ------------------------------------------------------------------
    # Preflight: validate every CLI login this run needs BEFORE any external
    # system is touched (§R6 / SC4). A failure here is structural — nothing
    # has been created — so it exits non-retryable. dry-run already returned
    # above (no live logins needed for a plan preview).
    # ------------------------------------------------------------------
    pf = preflight.run_preflight(
        deploy_target=target,
        with_deploy=with_deploy,
        with_railway=with_railway,
        railway_workspace=railway_workspace,
        railway_project_known=railway_project_known,
        with_github=with_github,
    )
    if pf.get("status") == "failed":
        return _fail(
            app_slug=slug,
            checkpoint="preflight",
            exit_code=pf.get("exit_code", 5),
            error_code=pf.get("error_code", "PREFLIGHT_FAILED"),
            error_message=pf.get("error_message", "preflight validation failed"),
            completed_steps=[],
            # No state file yet — nothing was created, so we can't (and
            # needn't) persist a checkpoint.
            state_path=None,
            state_obj=None,
            raise_on_failure=raise_on_failure,
            retryable=False,
        )

    # Resolve the GitHub owner after preflight (which checked `gh auth`). Never
    # assume the maintainer's account: other people run this CLI.
    if github_owner is None:
        github_owner = os.environ.get("GITHUB_USER", "").strip()
        if not github_owner and with_github:
            github_owner = github.logged_in_login() or ""

    def _repo_full_name() -> str:
        """``owner/slug`` for gh, from the created repo's URL when known."""
        created = github.repo_from_url(state_obj.resource_ids.get("github_repo_url", ""))
        if created:
            return created
        return f"{github_owner}/{slug}" if github_owner else slug

    def _repo_url() -> str:
        return state_obj.resource_ids.get("github_repo_url") or (
            f"https://github.com/{_repo_full_name()}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    app_dir.mkdir(parents=True, exist_ok=True)

    if template_dir is None:
        template_dir = template.default_template_dir()
    template_dir = Path(template_dir)

    # ------------------------------------------------------------------
    # Load (or create) the bootstrap state
    # ------------------------------------------------------------------
    state_obj: BootstrapState
    completed_steps: list[str] = []
    if resume and state_path.exists():
        try:
            state_obj = state.read_state(state_path)
            completed_steps = [k for k, v in state_obj.checkpoints.items() if v]
            # The KTD8 deploy-target check ran before preflight.
            # R8 resume gate: if the previous run ended in a STRUCTURAL
            # (non-retryable) failure, --resume must NOT re-attempt — a template
            # bug / broken app config / silent-no-op PATCH can never be fixed by
            # re-running the same steps, so a naive resume would either loop or
            # (worse) declare a broken app done. Refuse loudly and point the
            # operator at the underlying failure instead. (Retryable failures —
            # 429s, slow rollouts, transient CLI blips — leave the marker True/
            # None and resume proceeds normally.)
            if state_obj.last_failure_retryable is False:
                failed_code = state_obj.last_failure_code or "NON_RETRYABLE_FAILURE"
                return _fail(
                    app_slug=slug,
                    checkpoint="resume",
                    exit_code=3,
                    error_code=failed_code,
                    error_message=(
                        f"--resume refused: the previous run failed with a "
                        f"non-retryable (structural) error ({failed_code}) that "
                        f"re-running cannot fix. Repair the app/template and start "
                        f"a fresh run (delete {state_path} or omit --resume) instead."
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                    retryable=False,
                )
        except state.StateFileCorrupt as exc:
            return _fail(
                app_slug=slug,
                checkpoint="resume",
                exit_code=1,
                error_code="STATE_FILE_CORRUPT",
                error_message=str(exc),
                completed_steps=[],
                state_path=None,
                state_obj=None,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )
    else:
        state_obj = BootstrapState(
            app_slug=slug,
            variant=variant,
            scaffolded_by=scaffolded_by,
            created_at=datetime.now(tz=UTC),
            checkpoints={},
            resource_ids={},
            last_completed_step=None,
            deploy_target=target,
            auth_provider="google",
            railway_workspace=railway_workspace if target == "railway" else None,
            frontend=selected_frontend or "none",
        )

    def _mark(step: str) -> None:
        state_obj.checkpoints[step] = True
        state_obj.last_completed_step = step
        completed_steps.append(step)
        # Persist after every successful step so a crash mid-flight is
        # recoverable.
        try:
            state.write_state(state_path, state_obj)
        except state.StateFileEntropyError:
            # Fix #9: never swallow the entropy gate — a secret about to hit disk
            # must abort loudly, not be dropped and continue.
            raise
        except Exception:  # noqa: BLE001
            pass
        if progress is not None:
            progress(f"[green]✓[/green] {STEP_LABELS.get(step, step)}")

    def _progress(message: str) -> None:
        if progress is not None:
            progress(message)

    def _done(step: str) -> bool:
        return state_obj.checkpoints.get(step, False)

    # ------------------------------------------------------------------
    # Step 4: Create GitHub repo
    # ------------------------------------------------------------------
    # The Railway target creates the repo here. The Render target creates it
    # after the Blueprint validation step (KTD2), so the same helper runs there.
    github_result: dict | None = None

    def _create_github_repo_step() -> dict[str, Any] | None:
        """Run Step 4. Return a failure envelope, or ``None`` to continue."""
        nonlocal github_result
        if not with_github or _done(STEP_GITHUB):
            return None
        repo_name = _repo_full_name()
        gh_res = github.create_github_repo(name=repo_name, description=description)
        github_result = gh_res
        if gh_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_GITHUB,
                exit_code=3,
                error_code=gh_res.get("error_code", "GH_CLI_ERROR"),
                error_message=gh_res.get("error_message", "unknown gh failure"),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        state_obj.resource_ids["github_repo_url"] = gh_res.get("url", "")
        _mark(STEP_GITHUB)
        return None

    if not is_render:
        github_failure = _create_github_repo_step()
        if github_failure is not None:
            return github_failure

    # ------------------------------------------------------------------
    # Step 6: Create Railway project
    # ------------------------------------------------------------------
    railway_result: dict | None = None
    if with_railway and not _done(STEP_RAILWAY):
        # check(): if a Railway project is already linked (e.g. a prior run
        # ran `railway init` but crashed before marking the checkpoint), ADOPT
        # it instead of re-running init — which is not idempotent and errors on
        # re-run (R3 / SC2). `get_linked_project` is non-fatal: it degrades to
        # "not linked" on any ambiguity, so we fall through to init.
        linked = railway.get_linked_project(cwd=str(app_dir))
        if linked.get("linked"):
            # Finding 1 (P0): only ADOPT when the linked project's NAME matches
            # the app slug. If the cwd is linked to a DIFFERENT project (a prior
            # app's dir, a stale link, the wrong cwd), adopting it on faith would
            # silently provision env vars / Postgres / deploys against the WRONG
            # project. A None name means the link can't be verified — treat that
            # as a non-match too (an unverifiable adopt is as dangerous as a
            # wrong one). Fail loud + non-retryable: the operator must unlink or
            # run from the app directory (a loud stop is recoverable; a silent
            # wrong-project provision is not).
            linked_name = linked.get("name")
            if linked_name != slug:
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_RAILWAY,
                    exit_code=3,
                    error_code="RAILWAY_PROJECT_MISMATCH",
                    error_message=(
                        "refusing to adopt the currently-linked Railway "
                        f"project: this directory is linked to project "
                        f"'{linked_name if linked_name is not None else '<unknown>'}' "
                        f"but this run expected '{slug}'. Provisioning against "
                        "the wrong project would leak env vars / Postgres / a "
                        "deploy into it. Unlink it (`railway unlink`) or run the "
                        f"pipeline from the '{slug}' app directory, then retry."
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                    retryable=False,
                )
            railway_result = {
                "status": "success",
                "name": slug,
                "workspace": railway_workspace,
                "project_id": linked.get("project_id"),
                "service_id": linked.get("service_id"),
                "adopted": True,
            }
            project_id = linked.get("project_id")
            if project_id:
                # Persist IDs only (never secrets) — a UUID is entropy-gate
                # safe (hyphens segment it below the 32-char threshold).
                state_obj.resource_ids["railway_project_id"] = str(project_id)
        else:
            rw_res = railway.create_railway_project(
                name=slug, workspace=railway_workspace, cwd=str(app_dir)
            )
            railway_result = rw_res
            if rw_res.get("status") == "failed":
                # Transient Railway failures stay retryable (default) so
                # --resume can re-attempt; only structural failures opt out.
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_RAILWAY,
                    exit_code=3,
                    error_code=rw_res.get("error_code", "RAILWAY_CLI_ERROR"),
                    error_message=rw_res.get(
                        "error_message", "railway init failed"
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                )
            project_id = rw_res.get("project_id")
            if project_id:
                state_obj.resource_ids["railway_project_id"] = str(project_id)

        # `railway init` creates an EMPTY project with NO service — the next
        # `railway variables --set` would fail "Project has no services". Create
        # a service (named for the slug, same as the project) so env-set /
        # domain / deploy have a target. Idempotent: an already-present service
        # (adopt path / resume) is a tolerated adopt, so it is safe to call on
        # BOTH the fresh-init and adopt branches. A failure is transient →
        # retryable so --resume re-attempts.
        svc_res = railway.create_railway_service(service=slug, cwd=str(app_dir))
        if svc_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_RAILWAY,
                exit_code=3,
                error_code=svc_res.get("error_code", "RAILWAY_CLI_ERROR"),
                error_message=svc_res.get(
                    "error_message", "railway add --service failed"
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        service_id = svc_res.get("service_id")
        if service_id:
            # IDs only (never secrets) — entropy-gate safe.
            state_obj.resource_ids["railway_service_id"] = str(service_id)
        _mark(STEP_RAILWAY)

    # ------------------------------------------------------------------
    # Step 7.5: Provision Postgres (R4 / SC3)
    # ------------------------------------------------------------------
    # The orchestrator owns runtime wiring: it provisions Postgres so the
    # template's ``preDeployCommand: alembic upgrade head`` has a reachable DB
    # on first deploy (the Python rewrite dropped this, so apps crashed on
    # first request). Gated on ``with_db``; ``with_railway`` is implied because
    # Postgres is a Railway service attached to the linked project.
    if with_railway and with_db and not _done(STEP_POSTGRES):
        # check(): a resume must ADOPT an already-provisioned DB rather than
        # provision a second one (KTD4 / Risk R-c). ``has_database`` is
        # non-fatal — it degrades to "no DB" on any ambiguity, so we fall
        # through to ``add_database``.
        existing_db = railway.has_database(cwd=str(app_dir))
        if not existing_db.get("has_database"):
            db_res = railway.add_database(kind="postgres", cwd=str(app_dir))
            if db_res.get("status") == "failed":
                # A failed ``railway add`` is transient (auth blip, CLI/network
                # error) — stay retryable (default) so --resume re-attempts.
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_POSTGRES,
                    exit_code=3,
                    error_code=db_res.get("error_code", "RAILWAY_CLI_ERROR"),
                    error_message=db_res.get(
                        "error_message", "railway add --database postgres failed"
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                )
        # Link the DB to the APP service. Railway does NOT auto-inject
        # DATABASE_URL into the app service — the connection string lives on the
        # "Postgres" service, and the app service only receives it via an
        # explicit reference variable. Without this the app + the alembic
        # preDeployCommand boot with no DATABASE_URL and the container crashes on
        # startup (live-surfaced). The reference token itself is not a secret
        # (Railway resolves it server-side), so passing it on argv is safe.
        # Risk R-a: assumes the default DB service name "Postgres".
        db_ref_res = railway.set_env_var(
            "DATABASE_URL",
            "${{Postgres.DATABASE_URL}}",
            service=slug,
            cwd=str(app_dir),
        )
        if db_ref_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_POSTGRES,
                exit_code=3,
                error_code=db_ref_res.get("error_code", "RAILWAY_CLI_ERROR"),
                error_message=db_ref_res.get(
                    "error_message", "failed to set DATABASE_URL reference"
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        # Record only a non-secret marker that Postgres was provisioned/adopted.
        # The DATABASE_URL VALUE is never written to state (R8 entropy gate); we
        # only set a Railway reference variable above.
        state_obj.resource_ids["railway_postgres"] = "provisioned"
        _mark(STEP_POSTGRES)

    # ------------------------------------------------------------------
    # Step 7.75: Prod CORS wiring (R4 / SC3)
    # ------------------------------------------------------------------
    # Ordering decision: STEP_WIRING sits AFTER STEP_POSTGRES and BEFORE
    # STEP_TEMPLATE / git-commit / STEP_RAILWAY_DEPLOY. Two constraints pin it
    # here:
    #   1. The Railway service must already exist so it HAS a domain to capture
    #      — `railway domain` returns (generating on first call) the service
    #      domain once `railway init` (STEP_RAILWAY) has run. So wiring must be
    #      AFTER STEP_RAILWAY.
    #   2. CORS must be correct BEFORE the app is
    #      deployed and takes its first request — so wiring must be BEFORE
    #      STEP_RAILWAY_DEPLOY (the last step). Placing it before STEP_TEMPLATE
    #      keeps it comfortably ahead of commit + deploy.
    # The Python rewrite dropped the old shell steps that did this, so CORS
    # was unset. The Google redirect URI is set by the operator in Google Cloud
    # Console (see the app README), not here.
    # Gated on `with_railway`: no Railway ⇒ no prod domain ⇒ nothing to wire.
    if with_railway and not _done(STEP_WIRING):
        # act() — capture the assigned prod domain via `railway domain --json`
        # (NEVER decorated stdout — that parsing is the early live-run
        # failure class this unit kills). A capture failure is transient
        # (domain not ready yet / CLI blip) → retryable so --resume re-attempts.
        domain_res = railway.get_prod_domain(service=slug, cwd=str(app_dir))
        if domain_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_WIRING,
                exit_code=3,
                error_code=domain_res.get("error_code", "RAILWAY_CLI_ERROR"),
                error_message=domain_res.get(
                    "error_message", "railway domain capture failed"
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        domain = str(domain_res.get("domain"))
        prod_origin = f"https://{domain}"

        # New Google apps derive CORS from Railway's public domain. A
        # resumed legacy app still needs the old service variable.
        if not file_config:
            # act() — set CORS_ORIGINS on Railway to the prod origin so the deployed
            # app accepts cross-origin requests from its own frontend. set_env_var
            # returns a structured failure (no decorated-stdout parsing) — a CLI
            # error here is transient → retryable.
            cors_res = railway.set_env_var(
                name="CORS_ORIGINS",
                value=prod_origin,
                service=slug,
                cwd=str(app_dir),
            )
            if cors_res.get("status") == "failed":
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_WIRING,
                    exit_code=3,
                    error_code=cors_res.get("error_code", "RAILWAY_CLI_ERROR"),
                    error_message=cors_res.get(
                        "error_message", "railway variables --set CORS_ORIGINS failed"
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                )

        # Record the (non-secret) hostname — entropy-gate safe (dots/hyphens
        # split it below the 32-char high-entropy threshold).
        state_obj.resource_ids["railway_domain"] = domain
        _mark(STEP_WIRING)

    # ------------------------------------------------------------------
    # Step 8: Render Copier template
    # ------------------------------------------------------------------
    if not _done(STEP_TEMPLATE):
        copier_data = {
            "app_name": slug,
            "app_description": description,
            "python_package_name": slug.replace("-", "_"),
            "github_user": github_owner or "",
            "include_frontend": variant == "full" and with_frontend,
            # Copier asks this only when include_frontend is true, and its
            # validator refuses "vite".
            "frontend_framework": "expo",
            "with_db": with_db,
            "deploy_target": target,
            # Recorded explicitly: the Copier default stays "logto" (and is
            # refused) so `copier update` never changes an old Logto app.
            "auth_provider": "google",
            "file_config": file_config,
        }
        try:
            template.render_template(
                template_dir=template_dir,
                output_dir=output_dir,
                data=copier_data,
                variant=variant,
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(
                app_slug=slug,
                checkpoint=STEP_TEMPLATE,
                exit_code=3,
                error_code="TEMPLATE_RENDER_FAILED",
                error_message=str(exc),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )
        _mark(STEP_TEMPLATE)

    # ------------------------------------------------------------------
    # Step 8.5 (Render target): live Blueprint validation, then GitHub repo
    # ------------------------------------------------------------------
    # KTD2: `render blueprints validate` is a live, read-only API call against
    # the active workspace that preflight resolved. It creates nothing. It runs
    # BEFORE the GitHub repo is created, so an invalid Blueprint leaves no
    # repo behind. The wrapper classifies retryability (5xx / timeout only).
    # A resume validates again until the push is done, even when the
    # checkpoint is set: render.yaml or the active workspace can change
    # between runs, and the push must publish a file this run validated.
    blueprint_path = app_dir / "render.yaml"
    render_workspace_id = pf.get("render_workspace_id")
    render_workspace_name = pf.get("render_workspace_name")
    if is_render:
        if with_deploy and not _done(STEP_GIT_COMMIT):
            _progress(
                "[cyan]→[/cyan] Validating render.yaml with Render "
                f"(workspace {render_workspace_name or render_workspace_id}, read-only)..."
            )
            validate_res = render.validate_blueprint(
                str(blueprint_path), str(render_workspace_id), cwd=str(app_dir)
            )
            if validate_res.get("status") != "success":
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_RENDER_VALIDATE,
                    exit_code=3,
                    error_code=validate_res.get("error_code", "RENDER_VALIDATE_FAILED"),
                    error_message=validate_res.get(
                        "error_message", "render blueprints validate failed"
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                    retryable=bool(validate_res.get("retryable", False)),
                )
            if not _done(STEP_RENDER_VALIDATE):
                _mark(STEP_RENDER_VALIDATE)
        github_failure = _create_github_repo_step()
        if github_failure is not None:
            return github_failure

    # ------------------------------------------------------------------
    # Step 9: Push initial commit (if github)
    # ------------------------------------------------------------------
    if with_github and not _done(STEP_GIT_COMMIT):
        # Initialize and push from the rendered app directory. The GitHub URL
        # is HTTPS; using it avoids an SSH-agent prompt/hang in this
        # non-interactive pipeline.
        if app_dir.exists():
            _progress("[cyan]→[/cyan] Creating and pushing the initial Git commit...")
            repo_url = _repo_url()
            git_res = github.initialize_and_push_repo(
                cwd=app_dir,
                repo_url=repo_url,
                commit_message=f"Initial scaffold of {slug}",
                env=dict(os.environ),
            )
            if git_res.get("status") == "failed":
                return _fail(
                    app_slug=slug,
                    checkpoint=STEP_GIT_COMMIT,
                    exit_code=3,
                    error_code=git_res.get("error_code", "GH_GIT_ERROR"),
                    error_message=git_res.get(
                        "error_message", "failed to push the initial Git commit"
                    ),
                    completed_steps=completed_steps,
                    state_path=state_path,
                    state_obj=state_obj,
                    raise_on_failure=raise_on_failure,
                )
        _mark(STEP_GIT_COMMIT)

    # ------------------------------------------------------------------
    # Step 10: Deploy Railway
    # ------------------------------------------------------------------
    if with_railway and not _done(STEP_RAILWAY_DEPLOY):
        # `railway up` deploys the CURRENT DIRECTORY's code and resolves the
        # project from that directory's link. Provisioning now runs from the app
        # directory too, but we still explicitly refresh the project, service,
        # and environment link before `railway up -d`. This makes resumes and
        # manually moved directories deterministic.
        project_id = state_obj.resource_ids.get("railway_project_id")
        if not project_id:
            return _fail(
                app_slug=slug,
                checkpoint=STEP_RAILWAY_DEPLOY,
                exit_code=3,
                error_code="RAILWAY_PROJECT_ID_MISSING",
                error_message=(
                    "cannot link the app dir for deploy: no railway_project_id "
                    "in state (railway init did not capture it)."
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )
        _progress("[cyan]→[/cyan] Linking the app directory to Railway...")
        link_res = railway.link_project(
            project_id=project_id, service=slug, cwd=str(app_dir)
        )
        if link_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_RAILWAY_DEPLOY,
                exit_code=3,
                error_code=link_res.get("error_code", "RAILWAY_CLI_ERROR"),
                error_message=link_res.get("error_message", "railway link failed"),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        _progress("[cyan]→[/cyan] Uploading the application to Railway...")
        deploy_res = railway.deploy(detached=True, service=slug, cwd=str(app_dir))
        if deploy_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_RAILWAY_DEPLOY,
                exit_code=3,
                error_code=deploy_res.get("error_code", "RAILWAY_CLI_ERROR"),
                error_message=deploy_res.get(
                    "error_message", "railway up failed"
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        _progress("[cyan]→[/cyan] Waiting for Railway to build and deploy...")
        wait_res = railway.wait_for_deployment(
            service=slug,
            cwd=str(app_dir),
            on_status=lambda status: _progress(
                f"    Railway deployment status: [bold]{status}[/bold]"
            ),
        )
        if wait_res.get("status") == "failed":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_RAILWAY_DEPLOY,
                exit_code=3,
                error_code=wait_res.get("error_code", "RAILWAY_DEPLOY_FAILED"),
                error_message=wait_res.get(
                    "error_message", "Railway deployment failed"
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
            )
        _mark(STEP_RAILWAY_DEPLOY)

    # ------------------------------------------------------------------
    # Step 10.5: Final verify() gate — health only (R5 / R8 / KTD6)
    # ------------------------------------------------------------------
    # "Success" must mean the deployed app actually responds — not that the
    # pipeline printed a summary. Sign-in is not checked: the operator sets
    # the Google settings after the deploy. This runs AFTER the deploy is
    # marked done and BEFORE the success/state-delete below, so the state file
    # only vanishes once verify passes. Gated on `with_railway` (nothing was
    # deployed otherwise, so there is nothing to probe).
    #
    # Retryable choice (health-exhausted): a `/health` that never returns 200
    # within the poll bound is TRANSIENT → retryable. The Railway deployment
    # has already reached SUCCESS here, but a slow application startup / cold
    # start can still outlast a bounded health poll; the correct recovery is to
    # `--resume` once it settles (STEP_RAILWAY_DEPLOY is already marked, so
    # resume jumps straight back to verify — cheap). `--resume` is
    # operator-invoked, not automatic, so a genuinely-dead app cannot
    # infinite-loop on its own.
    verify_summary: dict[str, Any] | None = None
    if with_railway and not _done(STEP_VERIFY):
        _progress("[cyan]→[/cyan] Verifying the production deployment...")
        base_domain = state_obj.resource_ids.get("railway_domain")
        if not base_domain:
            # Fix 4 (P2): `with_railway` means an app was deployed, so STEP_WIRING
            # MUST have persisted a prod domain to probe. If it is missing we
            # would otherwise fall through and mark verify "done" WITHOUT any
            # health check — the silent-success class R5 exists to kill.
            # Fail loud, non-retryable (re-running can't conjure a domain that
            # wiring never recorded — the run is structurally broken).
            return _fail(
                app_slug=slug,
                checkpoint=STEP_VERIFY,
                exit_code=3,
                error_code="VERIFY_NO_DOMAIN",
                error_message=(
                    "no prod domain recorded in state to verify against, but "
                    "--railway implies a deployed app — refusing to mark verify "
                    "done without a health check (that would be silent "
                    "success). Delete the state file and re-run from scratch."
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )
        base_url = f"https://{base_domain}"
        verify_result = verify.verify_deployment(base_url)
        v_status = verify_result.get("status")
        if v_status == verify.STRUCTURAL:
            # Broken app — re-running won't fix it.
            return _fail(
                app_slug=slug,
                checkpoint=STEP_VERIFY,
                exit_code=3,
                error_code=verify_result.get("error_code", "VERIFY_FAILED"),
                error_message=verify_result.get(
                    "error_message",
                    verify_result.get("message", "verify structural failure"),
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=False,
            )
        if v_status == verify.TRANSIENT:
            # Health not up in bound — retry once it settles.
            return _fail(
                app_slug=slug,
                checkpoint=STEP_VERIFY,
                exit_code=3,
                error_code=verify_result.get("error_code", "VERIFY_FAILED"),
                error_message=verify_result.get(
                    "error_message",
                    verify_result.get("message", "verify transient failure"),
                ),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=True,
            )
        # Only reached on verify success (the no-domain case fails loud above).
        # auth_checked is always False: verify checks health only.
        verify_summary = {"auth_checked": bool(verify_result.get("auth_checked", False))}
        _mark(STEP_VERIFY)

    # ------------------------------------------------------------------
    # Step 11: Success — clean up state, return envelope
    # ------------------------------------------------------------------
    render_block: dict[str, Any] | None = None
    if is_render:
        validated = _done(STEP_RENDER_VALIDATE)
        blueprint_url: str | None = None
        if with_github:
            # The repo exists and holds the pushed scaffold (Steps 4 and 9).
            repo_url = _repo_url()
            blueprint_url = f"https://render.com/deploy?repo={repo_url}"
            next_step = (
                "Open blueprint_url and apply the Blueprint in the Render "
                "dashboard. Applying it creates paid Render resources."
            )
        else:
            next_step = (
                "Push this app to a GitHub repo, then open "
                "https://render.com/deploy?repo=<github-repo-url> or use "
                f"{RENDER_DASHBOARD_PATH} in the Render dashboard to apply "
                "render.yaml."
            )
        if not validated:
            next_step = (
                "Validate the Blueprint first with `render blueprints validate "
                "render.yaml`. " + next_step
            )
        render_block = {
            "workspace": render_workspace_name,
            "workspace_id": render_workspace_id,
            "blueprint_path": str(blueprint_path),
            "validated": validated,
            "status": "awaiting_blueprint_apply",
            "blueprint_url": blueprint_url,
            "next_step": next_step,
        }

    try:
        state.delete_state(state_path)
    except Exception:  # noqa: BLE001 — non-fatal
        pass

    return _success_envelope(
        app_slug=slug,
        variant=variant,
        scaffolded_by=scaffolded_by,
        github_result=github_result,
        railway_result=railway_result,
        railway_workspace=railway_workspace,
        completed_steps=completed_steps,
        dry_run=False,
        verify_summary=verify_summary,
        deploy_target=target,
        render_block=render_block,
        frontend=selected_frontend,
        file_config=file_config,
    )
