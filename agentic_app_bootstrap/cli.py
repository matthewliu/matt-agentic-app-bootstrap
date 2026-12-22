"""Top-level Typer app for the ``agentic-app-bootstrap`` bootstrap CLI.

Mirrors the per-app template pattern
(``templates/mini-app/template/{{ app_name }}/app/cli/main.py.jinja``):
a single root Typer with a global ``--json`` / ``--debug`` flag callback
and subcommands registered directly on the root.

Subcommands today:

  - ``agentic-app-bootstrap --version`` — print the version, exit.
  - ``agentic-app-bootstrap agent-context`` — emit the agent-context v1 envelope (stub today;
    task #10 populates real Typer introspection).
  - ``agentic-app-bootstrap create-app SLUG ...`` — scaffold + provision + deploy a
    new mini-app (task #9). Wraps :func:`agentic_app_bootstrap.bootstrap.orchestrator.
    orchestrate_create_app` with R11 canonical flags, R12 schema versioning,
    R4 exit-code translation, and R2 stdout discipline.
  - ``agentic-app-bootstrap list-apps`` — registry lister (task #10).

Stdout discipline (R2): the root callback stashes the ``--json`` boolean on
``ctx.obj``. Subcommands check it and route ALL human output via
:mod:`agentic_app_bootstrap.output`'s ``console`` (stderr-bound). In JSON mode,
``stdout`` is reserved for exactly one JSON line produced by ``render_json``.

Exception handling: the ``create-app`` callback wraps the orchestrator in
a try/except that translates any unhandled exception into a §R3 failure
envelope (exit code 3, error_code ``UNHANDLED_EXCEPTION``). A Python
traceback on stdout would corrupt the contract agent callers read,
so this safety net is load-bearing.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

import typer
from pydantic import ValidationError

from agentic_app_bootstrap import __version__, agent_context, list_apps, output
from agentic_app_bootstrap.bootstrap import orchestrator, preflight, template
from agentic_app_bootstrap.output_schema import (
    CURRENT_SCHEMA_VERSION,
    FailureEnvelope,
    SuccessEnvelope,
)



class DeployTarget(StrEnum):
    """``--deploy-target`` choices (KTD11)."""

    render = "render"
    railway = "railway"


class AuthProvider(StrEnum):
    """``--auth-provider`` choices. The flag is hidden: Google is the only
    provider, and ``logto`` exits with ``LOGTO_REMOVED`` (D3)."""

    google = "google"
    logto = "logto"


#: Flags removed with Logto sign-in. Each one stays hidden for one release and
#: exits 1 with ``REMOVED_FLAG`` and this message, so an old agent script gets
#: a clear JSON error instead of Click's generic "No such option".
REMOVED_FLAG_MESSAGES: dict[str, str] = {
    "--admin-keystore": "the Logto admin keystore was removed with Logto sign-in.",
    "--passphrase-fd": "the Logto admin keystore was removed with Logto sign-in.",
    "--platform-domain": "it named the Logto API identifiers; Logto sign-in was removed.",
    "--no-logto": "Logto sign-in was removed. Every app uses Google sign-in.",
    "--no-auth": "every app now uses Google sign-in; it cannot be turned off.",
    "--with-auth": "the static-dashboard variant was removed with Logto sign-in.",
}

#: Shown for a removed choice. The same tag name is in the Copier validators
#: (templates/mini-app/copier.yml); keep them equal.
LAST_LOGTO_HINT = orchestrator.LAST_LOGTO_HINT


def _from_command_line(ctx: typer.Context, name: str) -> bool:
    """True when parameter ``name`` was given on the command line.

    KTD11: an env-sourced value must never select or block a deploy target,
    so target resolution reads Click's parameter source, not the value.
    """
    source = ctx.get_parameter_source(name)
    return source is not None and source.name == "COMMANDLINE"


app = typer.Typer(
    name="agentic-app-bootstrap",
    help=(
        "Scaffold new apps with Google sign-in and Render by default. "
        "Use --json for machine-readable output."
    ),
    no_args_is_help=True,
)


def _version_callback(value: bool) -> None:
    if value:
        # Plain stdout for `--version`: matches the de-facto convention for
        # tools used in shell pipelines (`agentic-app-bootstrap --version | awk ...`).
        # This is a special case — NOT JSON mode — so writing to stdout is
        # correct and expected.
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    json_output: bool = typer.Option(
        False,
        "--json",
        help=(
            "Emit a single JSON object to stdout (machine-readable). All "
            "Rich/log output routes to stderr. Agents use this mode."
        ),
    ),
    debug: bool = typer.Option(
        False,
        "--debug",
        help="Verbose logging to stderr (secrets always redacted).",
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Print the agentic-app-bootstrap version and exit.",
    ),
) -> None:
    """agentic-app-bootstrap — global flags.

    Subcommands: create-app, list-apps, agent-context.
    """
    # `version` is consumed by `_version_callback` via `is_eager=True` — by
    # the time we get here, the version path has already exited. Naming the
    # parameter keeps it visible in `--help`.
    del version
    ctx.ensure_object(dict)
    ctx.obj["json"] = json_output
    ctx.obj["debug"] = debug


@app.command("agent-context")
def agent_context_cmd(
    ctx: typer.Context,
    json_output: bool = typer.Option(
        True,
        "--json/--no-json",
        help=(
            "Emit JSON to stdout (default). --no-json is reserved for future "
            "human-readable rendering; today there is no pretty mode."
        ),
    ),
) -> None:
    """Emit the agent-context v1 envelope: every command, arg, and exit code.

    Coding agents read this once per session to discover the CLI surface
    without hard-coding command names. Today the envelope is a stub with an
    empty ``commands`` list (task #10 wires real Typer introspection); the
    shape is stable so downstream parsers won't break when commands populate.

    Always JSON (machine-only). The ``--json`` flag is accepted both here and
    on the root callback (``agentic-app-bootstrap --json agent-context``) for
    consistency with sibling subcommands; today both routes emit the same
    single JSON line on stdout.
    """
    # `ctx` is unused today — the envelope shape is fixed and doesn't depend
    # on global flags. Kept for symmetry with future subcommands and so that
    # task #10's introspection can read sibling commands off `ctx.find_root()`.
    # `json_output` is currently a no-op (there is no pretty mode); accepting
    # the flag keeps the agent-discoverable surface uniform.
    del ctx, json_output
    data = agent_context.generate(app, version=__version__)
    output.render_json(data)


# ---------------------------------------------------------------------------
# create-app — Task #9
# ---------------------------------------------------------------------------


def _emit_failure(
    *,
    json_mode: bool,
    app_slug: str,
    variant: str | None,
    checkpoint: str | None,
    exit_code: int,
    error_code: str,
    error_message: str,
    completed_steps: list[str] | None = None,
    retryable: bool = True,
    extra: dict[str, Any] | None = None,
) -> None:
    """Render a failure consistently in pretty or JSON mode.

    In JSON mode: writes a single §R3 envelope line to stdout. In pretty
    mode: writes a Rich error panel to stderr. Either way, the caller
    follows up with ``raise typer.Exit(exit_code)``.

    ``retryable`` (Fix 10) is threaded onto the emitted envelope so callers
    (agent callers / ``--resume``) can tell a deterministic failure
    (bad flags, invalid slug, a failed preflight) from a transient one.
    Deterministic CLI failures pass ``retryable=False``; genuinely transient
    ones keep the ``True`` default.

    ``extra`` merges additional fields into the JSON envelope. The
    ``FailureEnvelope`` model allows extra fields (``extra="allow"``).
    """
    if json_mode:
        envelope = FailureEnvelope(
            app_slug=app_slug or "",
            variant=variant,
            checkpoint=checkpoint,
            exit_code=exit_code,
            error_code=error_code,
            error_message=error_message,
            completed_steps=completed_steps or [],
            retryable=retryable,
        )
        payload = envelope.model_dump(mode="json")
        if extra:
            payload.update(extra)
        output.render_json(payload)
    else:
        output.console.print(
            f"[red]Error[/red] ({error_code}, exit {exit_code}): {error_message}"
        )


@app.command("create-app")
def create_app_cmd(  # noqa: PLR0913 — Typer params, not internal kwargs
    ctx: typer.Context,
    slug: str = typer.Argument(
        ..., help="App slug (lowercase, ^[a-z][a-z0-9-]{1,48}[a-z0-9]$; starts with a letter)."
    ),
    description: str = typer.Option(
        "",
        "--description",
        help="One-line description; passed to gh repo create + Copier. Default: 'A mini-app'.",
    ),
    variant: str = typer.Option(
        "full",
        "--variant",
        help="Template variant: full | lightweight-api.",
    ),
    deploy_target: DeployTarget | None = typer.Option(
        None,
        "--deploy-target",
        case_sensitive=False,
        help=(
            "Where the app deploys: render (Blueprint in render.yaml) or "
            "railway. Default: railway when --no-railway or "
            "--railway-workspace is given on the command line, else render."
        ),
    ),
    # Hidden: every frontend is the Expo app. Older scripts and the recipe
    # runner still pass `--frontend expo`, which changes nothing. Any other
    # value fails with FRONTEND_CONFLICT (the Vite frontend was removed).
    frontend: str | None = typer.Option(None, "--frontend", hidden=True),
    no_deploy: bool = typer.Option(
        False,
        "--no-deploy",
        help=(
            "Skip the deploy provider. Render target: no Render CLI calls; "
            "render.yaml is still rendered. Railway target: same as --no-railway."
        ),
    ),
    output_dir: Path | None = typer.Option(
        None,
        "--output-dir",
        help=(
            "Parent directory for the generated app. Defaults to the checkout's parent "
            "for an editable install or the current directory for a wheel."
        ),
    ),
    railway_workspace: str | None = typer.Option(
        None,
        "--railway-workspace",
        help=(
            "Railway workspace ID or name; forwarded to `railway init -w`. "
            "It selects the Railway target. Only this flag sets it: a "
            "RAILWAY_WORKSPACE env var or .env value is ignored. Without it, "
            "preflight fails if your Railway login has more than one workspace."
        ),
    ),
    no_db: bool = typer.Option(
        False, "--no-db", help="Skip Postgres provisioning (R11)."
    ),
    no_frontend: bool = typer.Option(
        False,
        "--no-frontend",
        help=(
            "Skip the frontend (the Expo app for web, iOS, and Android). "
            "Required with --no-db (R11)."
        ),
    ),
    # Older scripts can still pass this flag. It changes nothing.
    _no_mobile: bool = typer.Option(False, "--no-mobile", hidden=True),
    no_railway: bool = typer.Option(
        False, "--no-railway", help="Skip Railway provisioning (local dev) (R11)."
    ),
    no_github: bool = typer.Option(
        False, "--no-github", help="Skip GitHub repo creation (local dev) (R11)."
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Short-circuit before any external call; emit a synthetic success envelope.",
    ),
    preflight_only: bool = typer.Option(
        False,
        "--preflight",
        help=(
            "Run only the CLI login checks (§R6) and exit; create nothing. "
            "Exit 0 if all checks pass."
        ),
    ),
    resume: bool = typer.Option(
        False,
        "--resume",
        help="Continue from `.bootstrap-state.json` checkpoint after a partial failure.",
    ),
    scaffolded_by: str = typer.Option(
        "manual",
        "--scaffolded-by",
        help="Provenance marker: `agent` (a coding agent) or `manual` (a person). §R18.",
    ),
    api_version: int = typer.Option(
        CURRENT_SCHEMA_VERSION,
        "--api-version",
        help=(
            f"Request a specific schema_version on the output envelope. "
            f"Today only {CURRENT_SCHEMA_VERSION} exists; passing anything "
            f"else exits 1 with a migration pointer (R12)."
        ),
    ),
    # Hidden. Google is the only provider; `logto` exits LOGTO_REMOVED (D3).
    auth_provider: AuthProvider | None = typer.Option(
        None,
        "--auth-provider",
        case_sensitive=False,
        hidden=True,
        help="Removed. Google is the only sign-in provider.",
    ),
    # Hidden, no effect: Postgres is on unless --no-db. It was the
    # static-dashboard opt-in; kept so old scripts still run.
    with_db: bool = typer.Option(
        False, "--with-db", hidden=True, help="No effect. Postgres is on unless --no-db."
    ),
    # Removed flags (D3): hidden for one release, each exits REMOVED_FLAG.
    keystore_path: str | None = typer.Option(
        None, "--admin-keystore", hidden=True, help="Removed."
    ),
    passphrase_fd: int | None = typer.Option(
        None, "--passphrase-fd", hidden=True, help="Removed."
    ),
    platform_domain: str | None = typer.Option(
        None, "--platform-domain", hidden=True, help="Removed."
    ),
    no_logto: bool = typer.Option(False, "--no-logto", hidden=True, help="Removed."),
    no_auth: bool = typer.Option(False, "--no-auth", hidden=True, help="Removed."),
    with_auth: bool = typer.Option(False, "--with-auth", hidden=True, help="Removed."),
) -> None:
    """Scaffold + provision + deploy a new mini-app end-to-end.

    Wraps :func:`agentic_app_bootstrap.bootstrap.orchestrator.orchestrate_create_app`
    with the R11 canonical flag set, R12 schema versioning, R4 exit-code
    contract, and R2 stdout discipline. Use ``--dry-run`` to validate the
    full plan without making any external calls.
    """
    json_mode = bool(ctx.obj and ctx.obj.get("json"))

    def _flag_error(error_code: str, message: str) -> None:
        _emit_failure(
            json_mode=json_mode,
            app_slug=slug,
            variant=variant,
            checkpoint="flag_validation",
            exit_code=1,
            error_code=error_code,
            error_message=message,
            retryable=False,
        )
        raise typer.Exit(code=1)

    # ------------------------------------------------------------------
    # Removed options (D3) — exit 1 before any work. Click's parameter
    # source tells a flag on the command line from a default.
    # ------------------------------------------------------------------
    removed = [
        flag
        for flag, name in (
            ("--admin-keystore", "keystore_path"),
            ("--passphrase-fd", "passphrase_fd"),
            ("--platform-domain", "platform_domain"),
            ("--no-logto", "no_logto"),
            ("--no-auth", "no_auth"),
            ("--with-auth", "with_auth"),
        )
        if _from_command_line(ctx, name)
    ]
    if removed:
        _flag_error(
            "REMOVED_FLAG",
            f"{removed[0]} was removed: {REMOVED_FLAG_MESSAGES[removed[0]]} "
            f"{LAST_LOGTO_HINT}",
        )
    if auth_provider is AuthProvider.logto:
        _flag_error(
            "LOGTO_REMOVED",
            "Logto sign-in was removed. Every app uses Google sign-in. "
            + LAST_LOGTO_HINT,
        )
    if variant == "static-dashboard":
        _flag_error(
            "VARIANT_REMOVED",
            "The static-dashboard variant was removed with Logto sign-in. "
            "Use --variant full or --variant lightweight-api. " + LAST_LOGTO_HINT,
        )
    if variant not in template.VALID_VARIANTS:
        # Same check as the orchestrator, here so --preflight refuses too.
        _flag_error(
            "INVALID_VARIANT",
            f"unknown variant {variant!r}; expected one of full | lightweight-api",
        )

    # ------------------------------------------------------------------
    # Flag validation (R11 + R12) — exit 1 on user errors before any work
    # ------------------------------------------------------------------
    if no_db and with_db:
        _flag_error(
            "CONFLICTING_FLAGS", "--no-db and --with-db are mutually exclusive (R11)."
        )

    if api_version != CURRENT_SCHEMA_VERSION:
        # R12: bumping requires agentic-app-bootstrap and its agent callers to
        # coordinate; we don't emit multi-version shapes.
        _flag_error(
            "UNSUPPORTED_API_VERSION",
            f"--api-version {api_version} not supported. Today only "
            f"version {CURRENT_SCHEMA_VERSION} exists. Version 2 removed the "
            "logto blocks from the JSON output. See docs/agent-manual.md.",
        )

    if scaffolded_by not in ("agent", "manual"):
        _flag_error(
            "INVALID_SCAFFOLDED_BY",
            f"--scaffolded-by must be 'agent' or 'manual' (got {scaffolded_by!r}).",
        )

    # ------------------------------------------------------------------
    # KTD11: resolve the deploy target. An explicit --deploy-target wins; a
    # command-line --no-railway or --railway-workspace selects railway; a
    # --resume uses the target in the existing state file (KTD8), so the same
    # command line resumes a run that started on Railway; else render.
    # Conflicts with the Render target are bad-flag user errors (exit 1, R4).
    # ------------------------------------------------------------------
    railway_workspace_given = _from_command_line(ctx, "railway_workspace")
    recorded = orchestrator.recorded_bootstrap_state(slug, output_dir) if resume else None
    # A run that started with Logto or static-dashboard cannot resume: the
    # steps it needs are gone. An old Railway state file with no auth_provider
    # was a Logto run. Refuse here, before --dry-run, --preflight, or any
    # write (the state file stays), with the same envelope as the orchestrator.
    refusal = (
        orchestrator.resume_refusal(
            recorded, orchestrator.default_state_path(slug, output_dir)
        )
        if recorded is not None
        else None
    )
    if refusal is not None:
        _emit_failure(
            json_mode=json_mode,
            app_slug=slug,
            variant=recorded.variant,
            checkpoint="resume",
            exit_code=1,
            error_code=refusal[0],
            error_message=refusal[1],
            completed_steps=[k for k, v in recorded.checkpoints.items() if v],
            retryable=False,
        )
        raise typer.Exit(code=1)
    recorded_target = recorded.deploy_target if recorded else None
    if deploy_target is not None:
        resolved_target = deploy_target.value
    elif no_railway or railway_workspace_given:
        resolved_target = DeployTarget.railway.value
    elif recorded_target is not None:
        resolved_target = recorded_target
    else:
        resolved_target = DeployTarget.render.value

    if resolved_target == DeployTarget.render.value:
        conflicts = [
            flag
            for flag, given in (
                ("--no-railway", no_railway),
                ("--railway-workspace", railway_workspace_given),
            )
            if given
        ]
        if conflicts:
            _flag_error(
                "DEPLOY_TARGET_CONFLICT",
                f"{', '.join(conflicts)} cannot be used with the Render "
                "deploy target. Use --deploy-target railway for these flags.",
            )
    is_render = resolved_target == DeployTarget.render.value

    # ------------------------------------------------------------------
    # Translate R11 flags → orchestrator booleans
    # ------------------------------------------------------------------
    resolved_with_db = not no_db
    resolved_with_frontend = not no_frontend
    resolved_with_railway = not no_railway and not no_deploy and not is_render
    resolved_with_deploy = not no_deploy
    resolved_with_github = not no_github

    # ------------------------------------------------------------------
    # --preflight: check the CLI logins only, then exit (§R6)
    # ------------------------------------------------------------------
    if preflight_only:
        # Refuse the frontend choices that a real run refuses, before any
        # credential check. A plain --resume of a run that recorded "no
        # frontend" replays it, as in the orchestrator. The resume
        # mismatch check runs only in a real run.
        pf_has_frontend = (
            variant == "full"
            and resolved_with_frontend
            and not (
                recorded is not None
                and recorded.resolved_frontend == "none"
                and frontend is None
            )
        )
        pf_frontend_error = orchestrator._frontend_conflict(
            frontend.lower() if frontend is not None else ("expo" if pf_has_frontend else None),
            has_frontend=pf_has_frontend,
            with_db=resolved_with_db,
        )
        if pf_frontend_error is not None:
            _emit_failure(
                json_mode=json_mode,
                app_slug=slug,
                variant=variant,
                checkpoint="preflight",
                exit_code=1,
                error_code="FRONTEND_CONFLICT",
                error_message=pf_frontend_error,
                retryable=False,
            )
            raise typer.Exit(code=1)
        # Same workspace rules as a real run, so `--resume --preflight` agrees
        # with `--resume`.
        pf_workspace, pf_project_known = orchestrator.resolve_railway_workspace(
            railway_workspace, recorded
        )
        pf = preflight.run_preflight(
            deploy_target=resolved_target,
            with_deploy=resolved_with_deploy,
            with_railway=resolved_with_railway,
            railway_workspace=pf_workspace,
            railway_project_known=pf_project_known,
            with_github=resolved_with_github,
        )
        if pf.get("status") == "failed":
            # Fix 10: a preflight failure is STRUCTURAL — a missing binary or
            # a logged-out CLI. Re-running the exact same command cannot fix
            # it, so mirror the orchestrator's retryable=False for the same
            # failure classes.
            _emit_failure(
                json_mode=json_mode,
                app_slug=slug,
                variant=variant,
                checkpoint="preflight",
                exit_code=pf.get("exit_code", 5),
                error_code=pf.get("error_code", "PREFLIGHT_FAILED"),
                error_message=pf.get("error_message", "preflight validation failed"),
                retryable=False,
            )
            raise typer.Exit(code=pf.get("exit_code", 5))
        if json_mode:
            output.render_json({"schema_version": CURRENT_SCHEMA_VERSION, **pf})
        else:
            output.console.print("[green]Preflight passed[/green] — all CLI logins work.")
        raise typer.Exit(code=0)

    # ------------------------------------------------------------------
    # Invoke orchestrator under a top-level exception net (R2/R3/R4)
    # ------------------------------------------------------------------
    try:
        result_dict: dict[str, Any] = orchestrator.orchestrate_create_app(
            slug,
            variant=variant,
            description=description,
            with_db=resolved_with_db,
            with_frontend=resolved_with_frontend,
            with_railway=resolved_with_railway,
            with_github=resolved_with_github,
            railway_workspace=railway_workspace,
            resume=resume,
            dry_run=dry_run,
            scaffolded_by=scaffolded_by,  # type: ignore[arg-type]
            output_dir=output_dir,
            raise_on_failure=True,
            progress=(None if json_mode else output.console.print),
            deploy_target=resolved_target,  # type: ignore[arg-type]
            with_deploy=resolved_with_deploy,
            frontend=frontend.lower() if frontend is not None else None,  # type: ignore[arg-type]
        )
    except SystemExit as exc:
        # The orchestrator stashes the §R3 failure envelope on .envelope and
        # raises SystemExit(code). Surface it through our JSON-or-pretty
        # rendering rather than letting Typer print its own message.
        envelope = getattr(exc, "envelope", None)
        if envelope is not None:
            if json_mode:
                # Validate through FailureEnvelope to lock the shape — drift
                # in the orchestrator's dict would fail loudly here.
                try:
                    fe = FailureEnvelope.model_validate(envelope)
                    output.render_json(fe.model_dump(mode="json"))
                except ValidationError:
                    # Shape drift: emit a best-effort envelope rather than
                    # corrupting stdout with raw orchestrator output.
                    output.render_json(envelope)
            else:
                output.console.print(
                    f"[red]Error[/red] ({envelope.get('error_code')}, "
                    f"exit {envelope.get('exit_code')}): "
                    f"{envelope.get('error_message')}"
                )
        # Re-raise with the same exit code so the shell sees it.
        code = exc.code if isinstance(exc.code, int) else 1
        raise typer.Exit(code=code) from exc
    except Exception as exc:  # noqa: BLE001 — final safety net
        # R2: no Python traceback on stdout under any circumstance. Any
        # unhandled exception → §R3 envelope with exit 3 (provisioning class)
        # and a clear error_code so the caller knows it's unexpected.
        _emit_failure(
            json_mode=json_mode,
            app_slug=slug,
            variant=variant,
            checkpoint="orchestrator_unhandled",
            exit_code=3,
            error_code="UNHANDLED_EXCEPTION",
            error_message=f"{type(exc).__name__}: {exc}",
        )
        raise typer.Exit(code=3) from exc

    # ------------------------------------------------------------------
    # Success: render via SuccessEnvelope (free schema validation)
    # ------------------------------------------------------------------
    try:
        envelope_model = SuccessEnvelope.model_validate(result_dict)
    except ValidationError as exc:
        # Shape drift between orchestrator and schema = a real bug; surface
        # it as an UNHANDLED_EXCEPTION rather than emit garbage.
        _emit_failure(
            json_mode=json_mode,
            app_slug=slug,
            variant=variant,
            checkpoint="envelope_validation",
            exit_code=3,
            error_code="ENVELOPE_VALIDATION_FAILED",
            error_message=str(exc),
            retryable=False,  # shape drift is a code bug, not transient
        )
        raise typer.Exit(code=3) from exc

    if json_mode:
        output.render_json(envelope_model.model_dump(mode="json"))
    else:
        # Pretty mode: a short summary on stderr (R2 keeps stdout clean
        # even in pretty mode so `agentic-app-bootstrap create-app foo | jq .` would
        # work were one ever tempted to do it).
        output.console.print(
            f"[green]Scaffolded[/green] [bold]{envelope_model.app_slug}[/bold] "
            f"(variant={envelope_model.variant}, "
            f"dry_run={envelope_model.dry_run})"
        )
        if envelope_model.auth and envelope_model.auth.get("next_step"):
            output.console.print(
                f"[yellow]![/yellow] {envelope_model.auth['next_step']}",
                soft_wrap=True,
            )
        if envelope_model.render:
            blueprint_url = envelope_model.render.get("blueprint_url")
            if blueprint_url:
                output.console.print(
                    f"[cyan]→[/cyan] Apply the Render Blueprint: {blueprint_url}",
                    soft_wrap=True,
                )
            elif envelope_model.render.get("next_step"):
                output.console.print(
                    f"[cyan]→[/cyan] Next step: {envelope_model.render['next_step']}",
                    soft_wrap=True,
                )


# ---------------------------------------------------------------------------
# list-apps — Task #10 (§R18 registry-only)
# ---------------------------------------------------------------------------


@app.command("list-apps")
def list_apps_cmd(
    ctx: typer.Context,
    root_dir: str | None = typer.Option(
        None,
        "--root-dir",
        help=(
            "Override the directory scanned for apps. Defaults to the checkout's parent "
            "for an editable install or the current directory for a wheel."
        ),
    ),
) -> None:
    """List sibling apps from on-disk ``.bootstrap-state.json`` files (§R18).

    Pure registry view — does NOT call GitHub, Render, or Railway to verify
    resources still exist. Agents use this for fast inventory without burning
    API quota. Operators (or a future ``agentic-app-bootstrap verify``) own live checks.

    Always emits JSON on stdout (machine-only today). The root ``--json`` flag
    is accepted but redundant; there is no pretty mode for ``list-apps``.
    """
    # ``json_mode`` is unused — list-apps is JSON-only today. We still honor
    # ``--json`` on the root callback (it's a no-op) so the surface is uniform
    # with sibling subcommands and so callers building ``agentic-app-bootstrap --json X``
    # wrappers don't have to special-case this command.
    del ctx
    override = Path(root_dir).expanduser() if root_dir else None
    envelope = list_apps.scan_registry(override)
    output.render_json(envelope.model_dump(mode="json"))


if __name__ == "__main__":
    app()
