"""Pydantic v2 models for the ``agentic-app-bootstrap create-app`` JSON contract.

Spec §R12 formalizes the create-app JSON envelopes as Pydantic models so
that:

  - The Typer command layer (``agentic_app_bootstrap.cli``) gets free validation
    when constructing the envelope — accidental shape drift fails fast
    in tests rather than silently producing a malformed contract that
    breaks agent callers downstream.
  - The schema is a single, importable source of truth for agent callers to
    introspect.
  - JSON serialization preserves shape across CPython versions.

Two envelopes are defined:

  - :class:`SuccessEnvelope` — emitted on a clean ``create-app`` run.
    Mirrors §A2's success shape with ``schema_version: 2`` pinned and the
    variant-skip semantic (the GitHub sub-block is ``None`` when
    ``--no-github`` was passed; the ``railway`` sub-block is always ``None``
    because Railway support was removed).

  - :class:`FailureEnvelope` — emitted on any non-zero exit when
    ``--json`` is set. Mirrors §R3's shape and carries the R4-aligned
    ``exit_code`` field so callers can both read the JSON and exit with
    the matching shell code.

Schema versioning (R12):

  - ``schema_version`` is the single source of truth. Today only ``2``
    exists. Version 2 removed the ``logto`` blocks (Logto sign-in was
    removed); version 1 had them.
  - The CLI takes ``--api-version N`` (default 2). When N != 2, the CLI
    rejects with a clear error pointing at the changelog — bumping the
    version requires agentic-app-bootstrap and its agent callers to
    coordinate. There is no "emit both shapes" mode (structurally
    impossible for a single JSON object).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


#: The only schema version that exists today. Bumping this breaks agent
#: callers that parse an older version — see §R12. Version 2 removed the
#: ``logto`` blocks from :class:`SuccessEnvelope` and :class:`ListAppsEntry`.
CURRENT_SCHEMA_VERSION: int = 2


class SuccessEnvelope(BaseModel):
    """§A2 / §R3 success shape — emitted on a clean ``create-app`` run.

    ``github`` is ``None`` when the step was skipped via ``--no-github``.
    ``railway`` is always ``None``: Railway support was removed, and the key
    stays so schema version 2 keeps its shape.

    ``cli`` describes the per-app CLI shipped by the template (binary
    name + env-var prefix).

    ``deploy_target`` is always ``render``. The following blocks describe
    manual setup:

    - ``render``: ``workspace``, ``workspace_id``, ``blueprint_path``,
      ``validated``, ``status`` (``awaiting_blueprint_apply``, or ``dry_run``),
      ``blueprint_url`` (``None`` when this run did not create the GitHub
      repo), and ``next_step``.
    - ``auth`` (Google sign-in setup): ``provider``, ``status`` (not configured),
      ``required_settings`` (setting names the operator must set, never
      values), ``limitations`` (what the app does not support yet), and
      ``next_step``.

    The model uses ``extra="allow"`` so the orchestrator can add fields
    over time (e.g. ``render.url``) without forcing a
    schema bump for additive changes. Removing or renaming a field is
    still a breaking change and requires a ``schema_version`` bump.
    """

    model_config = ConfigDict(extra="allow")

    schema_version: int = CURRENT_SCHEMA_VERSION
    status: Literal["success"] = "success"
    app_slug: str
    variant: str
    scaffolded_by: Literal["agent", "manual"]
    github: dict[str, Any] | None = None
    railway: dict[str, Any] | None = None
    deploy_target: Literal["render"] | None = None
    # None when the app has no frontend (R5).
    frontend: Literal["expo"] | None = None
    render: dict[str, Any] | None = None
    auth: dict[str, Any] | None = None
    cli: dict[str, Any] | None = None
    completed_steps: list[str] = []
    dry_run: bool = False


class FailureEnvelope(BaseModel):
    """§R3 failure shape — emitted on any non-zero exit when ``--json`` set.

    ``exit_code`` mirrors §R4's contract (1 user error, 2 auth, 3
    provisioning, 4 network, 5 misconfig, 6 rate-limited) so callers can
    cross-reference the JSON envelope with the process exit code.

    ``error_code`` is a short, stable, machine-readable token (e.g.
    ``INVALID_SLUG``, ``RENDER_VALIDATE_FAILED``, ``LOGTO_REMOVED``).
    ``error_message`` is the human-readable explanation.

    ``completed_steps`` lets ``--resume`` callers know what was already
    done before the failure. Empty list = nothing got committed.

    ``retryable`` (R8) tells ``--resume`` whether re-attempting is worth it.
    Defaults to ``True`` — transient failures (rate limits, network, auth
    hiccups) resume cleanly. Structural failures (invalid slug/variant,
    corrupt state, a template that won't render into a working app) set it
    to ``False`` so ``--resume`` refuses to loop on a genuinely broken app.
    Additive optional field with a default — no ``schema_version`` bump
    (the file's ``extra="allow"`` + default convention covers it).
    """

    model_config = ConfigDict(extra="allow")

    schema_version: int = CURRENT_SCHEMA_VERSION
    # ``failed`` is the canonical value every emitter writes
    # (orchestrator._failure_envelope, github._fail). Pinning the Literal to a single
    # value catches future drift at validation time rather than tolerating
    # the historic ``failure`` alias.
    status: Literal["failed"] = "failed"
    app_slug: str
    variant: str | None = None
    checkpoint: str | None = None
    exit_code: int
    error_code: str
    error_message: str
    completed_steps: list[str] = []
    retryable: bool = True


class ListAppsEntry(BaseModel):
    """One sibling app's registry entry as emitted by ``agentic-app-bootstrap list-apps``.

    Built purely from the on-disk ``.bootstrap-state.json`` file — §R18
    forbids live status checks (no HTTP, no shelling out to ``gh``).
    The ``github`` / ``railway`` sub-blocks are ``None`` when no
    corresponding resource IDs were ever persisted (e.g. ``--no-github``
    runs leave ``github`` empty). Only a state file from before Railway
    support was removed can have a ``railway`` block.

    ``state_file`` is the absolute path to the source state file — agents use
    this for `--resume` invocations or for cross-referencing the on-disk file.
    """

    model_config = ConfigDict(extra="allow")

    slug: str
    variant: str
    scaffolded_by: Literal["agent", "manual"]
    railway: dict[str, Any] | None = None
    github: dict[str, Any] | None = None
    created_at: datetime
    state_file: str


class ListAppsEnvelope(BaseModel):
    """§R18 registry-lister envelope for ``agentic-app-bootstrap list-apps``.

    Pure registry view — derived entirely from sibling-directory state files
    next to the agentic-app-bootstrap repo. No live status calls. Empty ``apps`` list
    is a valid response (no siblings yet, or scan target missing).
    """

    model_config = ConfigDict(extra="allow")

    schema_version: int = CURRENT_SCHEMA_VERSION
    status: Literal["success"] = "success"
    apps: list[ListAppsEntry] = []
    scanned_dir: str
