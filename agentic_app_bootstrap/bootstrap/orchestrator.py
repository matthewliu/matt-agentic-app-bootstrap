"""Bootstrap orchestrator — wires preflight → template → Render validation → github.

This module is the single integration seam for ``agentic-app-bootstrap create-app``.
Every app deploys to Render with ``render.yaml``. Railway support was removed:
a ``--resume`` of a run that started on Railway fails with ``RAILWAY_REMOVED``.
Each external concern lives in its own sibling module
(:mod:`agentic_app_bootstrap.bootstrap.github`,
:mod:`agentic_app_bootstrap.bootstrap.render`,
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
  existing URL on duplicate); the orchestrator just avoids re-issuing API
  calls unnecessarily by consulting the checkpoint.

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
    pnpm,
    preflight,
    render,
    state,
    template,
    uv,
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
STEP_TEMPLATE = "template"
STEP_UV_LOCK = "uv_lock"
STEP_LOCKFILE = "lockfile"
STEP_GIT_COMMIT = "git_commit"
STEP_RENDER_VALIDATE = "render_validate"

STEP_LABELS = {
    STEP_GITHUB: "GitHub repository ready",
    STEP_TEMPLATE: "Application template rendered",
    STEP_UV_LOCK: "uv.lock written",
    STEP_LOCKFILE: "pnpm-lock.yaml written",
    STEP_GIT_COMMIT: "Initial Git commit prepared",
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
#: The last release with Railway support. The Copier validator in
#: ``templates/mini-app/copier.yml`` names the same tag: keep them equal.
FINAL_RAILWAY_TAG = "railway-final"
#: Shown for every Railway refusal (CLI flags and ``--resume``).
RAILWAY_REMOVED_MESSAGE = (
    "Railway support was removed. Every app deploys to Render with render.yaml. "
    f"The git tag {FINAL_RAILWAY_TAG} keeps the last version with Railway."
)
#: A ``--resume`` of a run that started on Railway (refused like a Logto run).
RAILWAY_RESUME_MESSAGE = (
    "--resume refused: this run started with the Railway deploy target. "
    + RAILWAY_REMOVED_MESSAGE
    + f" Finish the run from the git tag {FINAL_RAILWAY_TAG}. Or stop it: first "
    "delete what it created, then delete the app folder and its "
    ".bootstrap-state.json, and start a new run."
)


def resume_refusal(
    recorded: state.BootstrapState, resume_path: Path
) -> tuple[str, str] | None:
    """Return ``(error_code, message)`` when this version cannot resume the run.

    A run that started with Logto sign-in (recorded, or an old Railway state
    file with no ``auth_provider``) gets ``LOGTO_REMOVED``. A static-dashboard
    run gets ``VARIANT_REMOVED``: resuming it as ``full`` would render a
    backend over a folder that has none. A run that started on Railway
    (recorded, or a state file from before the ``deploy_target`` field) gets
    ``RAILWAY_REMOVED``. The CLI and the orchestrator call this before
    preflight, a dry run, or any write, so the state file stays.
    """
    if recorded.resolved_auth_provider != "google":
        code, message = "LOGTO_REMOVED", LOGTO_RESUME_MESSAGE
    elif recorded.variant == "static-dashboard":
        code, message = "VARIANT_REMOVED", STATIC_DASHBOARD_RESUME_MESSAGE
    elif recorded.deploy_target == "railway":
        code, message = "RAILWAY_REMOVED", RAILWAY_RESUME_MESSAGE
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
    completed_steps: list[str],
    dry_run: bool = False,
    render_block: dict[str, Any] | None = None,
    planned_steps: list[str] | None = None,
    file_config: bool = False,
    frontend: Literal["expo"] | None = None,
) -> dict[str, Any]:
    """Build the §A2/§R3 success envelope.

    Skipped sub-blocks are emitted as ``None`` (callers / JSON consumers
    treat absence vs null as equivalent; staying with explicit nulls keeps
    the shape stable across variants).

    ``deploy_target`` is always ``render``. The ``railway`` key stays in
    schema version 2 and is always ``None``: Railway support was removed.
    ``render`` contains Blueprint details. The ``auth`` block lists the
    manual Google sign-in setup. The dry run includes the planned steps.
    """
    envelope: dict[str, Any] = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "status": "success",
        "app_slug": app_slug,
        "variant": variant,
        "scaffolded_by": scaffolded_by,
        "deploy_target": "render",
        # ``expo`` (universal client in client/), or None when the app has
        # no frontend.
        "frontend": frontend,
        "completed_steps": completed_steps,
        "github": github_result,
        "railway": None,
        "render": render_block,
    }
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
            "AUTH_ALLOWED_EMAILS": "config/render.toml:[auth].auth_allowed_emails",
            "APP_BASE_URL": "config/render.toml:[auth].app_base_url",
        }
    if planned_steps is not None:
        envelope["planned_steps"] = planned_steps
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


def orchestrate_create_app(
    slug: str,
    *,
    variant: str = "full",
    description: str = "",
    with_db: bool = True,
    with_frontend: bool = True,
    with_github: bool = True,
    resume: bool = False,
    dry_run: bool = False,
    scaffolded_by: Literal["agent", "manual"] = "manual",
    output_dir: Path | None = None,
    state_path: Path | None = None,
    template_dir: Path | None = None,
    raise_on_failure: bool = True,
    github_owner: str | None = None,
    progress: Callable[[str], None] | None = None,
    with_deploy: bool = True,
    frontend: Literal["expo"] | None = None,
) -> dict[str, Any]:
    """Scaffold a new mini-app and prepare its Render deploy.

    The function is UI-free: it returns a dict (the §R3 envelope) and lets
    the Typer command layer handle JSON-vs-Rich rendering. Every app uses
    Google sign-in; no identity resource is provisioned. Every app deploys
    to Render: the order is preflight, template, Blueprint validation, then
    GitHub repo creation and push, so a failed validation leaves no GitHub
    repo behind (KTD2). The person applies the Blueprint; this function
    creates no Render resource.

    Args:
      slug: Lowercase app slug. Validated against §R5 regex at function
        entry; invalid → ``SystemExit(1)`` before any external call.
      variant: ``full`` | ``lightweight-api``.
      description: One-line description (passed to ``gh repo create``
        and the Copier ``app_description`` variable). Blank or omitted
        gives ``DEFAULT_APP_DESCRIPTION``.
      with_db: Skip Postgres provisioning if False (template-level).
      with_frontend: Render the web frontend for the ``full`` variant.
      with_github: ``--no-github`` opt-out for local dev only.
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
      with_deploy: False (``--no-deploy``) skips the Render preflight
        checks and the Blueprint validation. ``render.yaml`` is still
        rendered.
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

    recorded_state = None
    if resume:
        resume_path = Path(state_path) if state_path is not None else default_state_path(
            slug, output_dir
        )
        try:
            recorded_state = state.read_state(resume_path)
        except (FileNotFoundError, state.StateFileCorrupt):
            pass  # The normal resume path reports these errors.
    # LOGTO_REMOVED / VARIANT_REMOVED / RAILWAY_REMOVED: a run that started
    # with Logto sign-in, the static-dashboard variant, or the Railway deploy
    # target cannot continue. This version has no code for any of them, and
    # switching the half-made app would leave old resources and files behind.
    # Refuse before the dry-run preview, preflight, or any write, so the
    # state file stays.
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
    # New apps keep their non-secret settings in config/render.toml. A
    # resume of an app rendered before that option keeps env-var config.
    file_config = True
    if recorded_state and recorded_state.checkpoints.get(STEP_TEMPLATE):
        source_dir = Path(output_dir) if output_dir is not None else _default_output_dir()
        try:
            answers = yaml.safe_load((source_dir / slug / ".copier-answers.yml").read_text())
        except (OSError, yaml.YAMLError):
            answers = None
        file_config = isinstance(answers, dict) and answers.get("file_config") is True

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
        planned = ["preflight", STEP_TEMPLATE, STEP_UV_LOCK]
        if selected_frontend is not None:
            planned.append(STEP_LOCKFILE)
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
            completed_steps=[],
            dry_run=True,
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
    app_dir = output_dir / slug

    if state_path is None:
        state_path = default_state_path(slug, output_dir)
    state_path = Path(state_path)

    # A resume of a Railway run (the only other target a state file can
    # record) was refused above with RAILWAY_REMOVED, before the dry run.

    # ------------------------------------------------------------------
    # Preflight: validate every CLI login this run needs BEFORE any external
    # system is touched (§R6 / SC4). A failure here is structural — nothing
    # has been created — so it exits non-retryable. dry-run already returned
    # above (no live logins needed for a plan preview).
    # ------------------------------------------------------------------
    pf = preflight.run_preflight(
        with_deploy=with_deploy,
        with_github=with_github,
        with_frontend=selected_frontend is not None,
        with_uv=True,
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
            # A Railway run was refused before the dry run (RAILWAY_REMOVED).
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
            deploy_target="render",
            auth_provider="google",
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
    # Step 4: Create GitHub repo (defined here, run after the Blueprint
    # validation step, KTD2)
    # ------------------------------------------------------------------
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
            # Recorded explicitly: the Copier default stays "railway" (and is
            # refused) so `copier update` never changes an old Railway app.
            "deploy_target": "render",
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
    # Step 8.1: write uv.lock (every app)
    # ------------------------------------------------------------------
    # The generated Dockerfile and CI run `uv sync --locked` when the repo
    # has uv.lock. Writing it here puts it in the initial commit, so the
    # first Render build installs locked Python versions. It runs before the
    # GitHub repo is created, so a failure leaves no repo behind; --resume
    # retries it. A state file from before this step has no uv_lock
    # checkpoint: a resume of that run writes the lock only when the initial
    # commit is not made yet, so the lock is never left out of a commit.
    if not _done(STEP_UV_LOCK) and not _done(STEP_GIT_COMMIT):
        _progress("[cyan]→[/cyan] Writing uv.lock (uv lock)...")
        uv_res = uv.write_lockfile(app_dir)
        if uv_res.get("status") != "success":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_UV_LOCK,
                exit_code=uv_res.get("exit_code", 3),
                error_code=uv_res.get("error_code", "UV_LOCKFILE_FAILED"),
                error_message=uv_res.get("error_message", "uv lock step failed"),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=bool(uv_res.get("retryable", True)),
            )
        _mark(STEP_UV_LOCK)

    # ------------------------------------------------------------------
    # Step 8.2: write pnpm-lock.yaml (Expo frontend only)
    # ------------------------------------------------------------------
    # The generated Dockerfile and CI use --frozen-lockfile when the repo has
    # a lockfile. Writing it here puts it in the initial commit, so the first
    # Render build installs locked versions. It runs before the GitHub repo
    # is created, so a failure leaves no repo behind; --resume retries it.
    if selected_frontend is not None and not _done(STEP_LOCKFILE):
        _progress("[cyan]→[/cyan] Writing pnpm-lock.yaml (pnpm install --lockfile-only)...")
        lock_res = pnpm.write_lockfile(app_dir)
        if lock_res.get("status") != "success":
            return _fail(
                app_slug=slug,
                checkpoint=STEP_LOCKFILE,
                exit_code=lock_res.get("exit_code", 3),
                error_code=lock_res.get("error_code", "PNPM_LOCKFILE_FAILED"),
                error_message=lock_res.get("error_message", "pnpm lockfile step failed"),
                completed_steps=completed_steps,
                state_path=state_path,
                state_obj=state_obj,
                raise_on_failure=raise_on_failure,
                retryable=bool(lock_res.get("retryable", True)),
            )
        _mark(STEP_LOCKFILE)

    # ------------------------------------------------------------------
    # Step 8.5: live Blueprint validation, then GitHub repo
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
    # Step 11: Success — clean up state, return envelope
    # ------------------------------------------------------------------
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
        completed_steps=completed_steps,
        dry_run=False,
        render_block=render_block,
        frontend=selected_frontend,
        file_config=file_config,
    )
