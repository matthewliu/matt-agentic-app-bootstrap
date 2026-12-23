"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.orchestrator`.

The orchestrator wires preflight → template → Render Blueprint validation →
GitHub → state together. These tests mock every external module and assert:

- Slug validation per spec §R5 exits 1 BEFORE any external call.
- §R14 idempotency + resume: a partial failure leaves the state file with
  the right checkpoints; ``resume=True`` skips already-done steps.
- Failure envelope shape matches §R3.
- ``dry_run=True`` short-circuits before any external call.
- ``scaffolded_by`` is plumbed into the state file.
- A resume of a run that started with Logto fails with ``LOGTO_REMOVED``.
- Railway support was removed: a resume of a Railway run fails with
  ``RAILWAY_REMOVED``, and no Railway code path is left.
"""

from __future__ import annotations

import inspect
import json
from datetime import datetime, UTC
from pathlib import Path
from unittest import mock

import pytest

from agentic_app_bootstrap.bootstrap import orchestrator
from agentic_app_bootstrap.bootstrap.state import BootstrapState


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_RENDER_PREFLIGHT_OK = {
    "status": "success",
    "checkpoint": "preflight",
    "render_workspace_id": "tea-abc123",
    "render_workspace_name": "My Workspace",
}


def _patch_all(monkeypatch, tmp_path, *, github_result=None, raise_in=None,
               preflight_result=None, render_validate_result=None):
    """Patch every external dependency the orchestrator touches.

    Returns a dict of MagicMock objects keyed by short module name so tests
    can introspect calls/args/counts.

    ``preflight_result`` overrides the stubbed ``run_preflight`` return: by
    default preflight PASSES and reports a Render workspace; pass a
    ``{"status": "failed", ...}`` dict to exercise the preflight-abort path.
    """
    # github
    if github_result is None:
        github_result = {
            "status": "success",
            "repo": "example-owner/foo",
            "url": "https://github.com/example-owner/foo",
        }
    if raise_in == "github":
        # github wrapper *returns* a failure dict; raising simulates worse path
        github_mock = mock.MagicMock(
            return_value={
                "status": "failed",
                "error_code": "GH_AUTH_FAILED",
                "exit_code": 1,
                "error_message": "not logged in",
            }
        )
    else:
        github_mock = mock.MagicMock(return_value=github_result)
    monkeypatch.setattr(orchestrator.github, "create_github_repo", github_mock)
    # Never call the real gh in unit tests; pretend gh is logged in.
    monkeypatch.setattr(
        orchestrator.github, "logged_in_login", lambda timeout=15: "example-owner"
    )

    github_push_mock = mock.MagicMock(return_value={"status": "success"})
    monkeypatch.setattr(
        orchestrator.github, "initialize_and_push_repo", github_push_mock
    )

    # template
    if raise_in == "template":
        render_template_mock = mock.MagicMock(side_effect=RuntimeError("copier blew up"))
    else:
        render_template_mock = mock.MagicMock(return_value=None)
    monkeypatch.setattr(orchestrator.template, "render_template", render_template_mock)

    # preflight — stubbed to PASS by default so tests don't need real
    # gh/render logins.
    if preflight_result is None:
        preflight_result = dict(_RENDER_PREFLIGHT_OK)
    preflight_mock = mock.MagicMock(return_value=preflight_result)
    monkeypatch.setattr(orchestrator.preflight, "run_preflight", preflight_mock)

    # render.validate_blueprint — patched on the render module itself so it is
    # stubbed however the orchestrator reaches it. Default: the Blueprint is
    # valid.
    from agentic_app_bootstrap.bootstrap import render as render_mod

    if render_validate_result is None:
        render_validate_result = {"status": "success", "valid": True, "plan": {}}
    render_validate_mock = mock.MagicMock(return_value=render_validate_result)
    monkeypatch.setattr(render_mod, "validate_blueprint", render_validate_mock)

    # pnpm.write_lockfile — never run the real pnpm (it needs the network).
    lockfile_mock = mock.MagicMock(
        return_value={"status": "success", "path": "pnpm-lock.yaml"}
    )
    monkeypatch.setattr(orchestrator.pnpm, "write_lockfile", lockfile_mock)

    # uv.write_lockfile — never run the real uv (it needs the network).
    uv_lock_mock = mock.MagicMock(return_value={"status": "success", "path": "uv.lock"})
    monkeypatch.setattr(orchestrator.uv, "write_lockfile", uv_lock_mock)

    # state — write_state writes a file; we let it actually write to tmp
    return {
        "uv_lock": uv_lock_mock,
        "lockfile": lockfile_mock,
        "render_validate": render_validate_mock,
        "preflight": preflight_mock,
        "github": github_mock,
        "github_push": github_push_mock,
        "render_template": render_template_mock,
    }


def _render_run(tmp_path, **overrides):
    kwargs = {
        "slug": "foo",
        "description": "x",
        "output_dir": tmp_path / "out",
        "state_path": tmp_path / ".bootstrap-state.json",
        "scaffolded_by": "manual",
    }
    kwargs.update(overrides)
    return orchestrator.orchestrate_create_app(**kwargs)


# ---------------------------------------------------------------------------
# Railway support was removed
# ---------------------------------------------------------------------------


def test_orchestrator_takes_no_railway_or_deploy_target_argument():
    params = set(inspect.signature(orchestrator.orchestrate_create_app).parameters)
    assert not {"with_railway", "railway_workspace", "deploy_target"} & params
    assert not hasattr(orchestrator, "railway")
    assert not hasattr(orchestrator, "resolve_railway_workspace")


def test_railway_removed_message_names_render_and_the_tag():
    message = orchestrator.RAILWAY_REMOVED_MESSAGE
    assert message.startswith(
        "Railway support was removed. Every app deploys to Render with render.yaml."
    )
    assert orchestrator.FINAL_RAILWAY_TAG == "railway-final"
    assert "railway-final" in message


def test_final_railway_tag_matches_the_copier_validator():
    """The orchestrator and copier.yml name the same tag."""
    copier_yml = Path(__file__).resolve().parents[2] / "templates" / "mini-app" / "copier.yml"
    assert orchestrator.FINAL_RAILWAY_TAG in copier_yml.read_text()


@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize(
    "deploy_field",
    [', "deploy_target": "railway"', ""],
    ids=["recorded-railway", "no-target-field"],
)
def test_resume_of_a_railway_run_fails_railway_removed_and_keeps_state(
    monkeypatch, tmp_path, dry_run, deploy_field
):
    """A run that started on Railway cannot resume: this version has no
    Railway code. A state file from before the ``deploy_target`` field was a
    Railway run too. The refusal comes before the dry-run preview and
    preflight, names Render and the final Railway tag, points at the manual
    delete steps, and does not change the state file."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"github": true, "railway": true}, '
        '"resource_ids": {"railway_project_id": "6ba7b810-9dad-11d1-80b4-00c04fd430c8"}, '
        '"last_completed_step": "railway", "auth_provider": "google", '
        f'"railway_workspace": "agent-sandbox", "frontend": "expo"{deploy_field}}}'
    )
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path)

    result = _render_run(
        tmp_path, resume=True, dry_run=dry_run, raise_on_failure=False
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "RAILWAY_REMOVED"
    assert result["checkpoint"] == "resume"
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    assert result["completed_steps"] == ["github", "railway"]
    assert orchestrator.RAILWAY_REMOVED_MESSAGE in result["error_message"]
    assert orchestrator.FINAL_RAILWAY_TAG in result["error_message"]
    assert orchestrator.RAILWAY_MANUAL_DELETE_HINT in result["error_message"]
    assert str(state_path) in result["error_message"]
    assert state_path.read_text() == before
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    mocks["github"].assert_not_called()


def test_resume_of_a_railway_run_raises_systemexit_by_default(monkeypatch, tmp_path):
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {}, "resource_ids": {}, "last_completed_step": null, '
        '"auth_provider": "google", "deploy_target": "railway", "frontend": "expo"}'
    )
    _patch_all(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        _render_run(tmp_path, resume=True)
    assert exc_info.value.code == 1
    assert exc_info.value.envelope["error_code"] == "RAILWAY_REMOVED"


def test_success_envelope_targets_render_and_has_a_null_railway_block(
    monkeypatch, tmp_path
):
    """Schema version 2 keeps the ``railway`` key; it is always null."""
    _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path)
    assert result["status"] == "success"
    assert result["schema_version"] == 2
    assert result["deploy_target"] == "render"
    assert "railway" in result
    assert result["railway"] is None
    assert "verify" not in result


def test_new_runs_record_render_in_copier_data_and_state(monkeypatch, tmp_path):
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_BLUEPRINT_INVALID",
            "exit_code": 1,
            "error_message": "bad",
            "retryable": False,
        },
    )
    _render_run(tmp_path, raise_on_failure=False)
    assert mocks["render_template"].call_args.kwargs["data"]["deploy_target"] == "render"
    from agentic_app_bootstrap.bootstrap import state as state_mod

    saved = state_mod.read_state(tmp_path / ".bootstrap-state.json")
    assert saved.deploy_target == "render"
    assert saved.railway_workspace is None
    assert saved.auth_provider == "google"


# ---------------------------------------------------------------------------
# Slug validation (§R5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_slug",
    [
        "Foo",          # uppercase
        "-bar",         # leading hyphen
        "foo bar",      # space
        "a",            # too short (regex requires >=3 chars total)
        "foo--",        # trailing hyphen
        "foo_bar",      # underscore not in class
        "a" * 60,       # too long (>50)
        "",             # empty
        "FOO",
        "foo.bar",
    ],
)
def test_invalid_slug_exits_one_before_external_calls(bad_slug, monkeypatch, tmp_path):
    """§R5: invalid slug → SystemExit(1) BEFORE any external module fires."""
    mocks = _patch_all(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug=bad_slug,
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
        )
    assert exc_info.value.code == 1
    # No external call fired:
    mocks["preflight"].assert_not_called()
    mocks["github"].assert_not_called()
    mocks["render_template"].assert_not_called()


@pytest.mark.parametrize(
    "good_slug",
    [
        "foo",
        "foo-bar",
        "foo-bar-baz",
        "yc-companies",
        "abc123",
        "a1b",
        "habit-tracker",
    ],
)
def test_valid_slug_proceeds_past_validation(good_slug, monkeypatch, tmp_path):
    """Sanity check: good slugs reach the template step."""
    mocks = _patch_all(monkeypatch, tmp_path)
    output_dir = tmp_path / "out"
    result = orchestrator.orchestrate_create_app(
        slug=good_slug,
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=False,
        scaffolded_by="manual",
        output_dir=output_dir,
    )
    assert result["status"] == "success"
    mocks["render_template"].assert_called_once()


# ---------------------------------------------------------------------------
# Failure envelope & exit code
# ---------------------------------------------------------------------------


def test_github_failure_returns_failure_envelope(monkeypatch, tmp_path):
    """A wrapper returning a {status: failed, ...} envelope is treated as fatal."""
    _patch_all(monkeypatch, tmp_path, raise_in="github")
    output_dir = tmp_path / "out"
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=True,
            output_dir=output_dir,
            state_path=state_path,
            scaffolded_by="manual",
        )
    assert exc_info.value.code != 0
    # The state file records the failure; github is not done (Pydantic compact JSON)
    assert state_path.exists()
    raw = state_path.read_text()
    assert '"last_failure_code":"GH_AUTH_FAILED"' in raw
    assert '"github":true' not in raw
    assert '"github": true' not in raw


# ---------------------------------------------------------------------------
# Resume: --resume skips already-done steps
# ---------------------------------------------------------------------------


def test_resume_skips_already_done_steps(monkeypatch, tmp_path):
    """After the template, validation, and GitHub steps succeeded but the push
    was still pending, --resume must NOT re-render the template or re-create
    the repo. It validates again (the push is not done) and pushes."""
    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    pre_state = BootstrapState(
        app_slug="foo",
        variant="full",
        scaffolded_by="manual",
        created_at=datetime.now(tz=UTC),
        checkpoints={
            "template": True,
            "render_validate": True,
            "github": True,
        },
        resource_ids={"github_repo_url": "https://github.com/example-owner/foo"},
        last_completed_step="github",
        deploy_target="render",
        auth_provider="google",
        frontend="none",
    )
    from agentic_app_bootstrap.bootstrap import state as state_mod
    state_mod.write_state(state_path, pre_state)

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
    )
    assert result["status"] == "success"
    # Done steps are skipped, not re-run.
    mocks["render_template"].assert_not_called()
    mocks["github"].assert_not_called()
    # The still-pending steps run to completion.
    mocks["render_validate"].assert_called_once()
    mocks["github_push"].assert_called_once()
    assert mocks["github_push"].call_args.kwargs["repo_url"] == (
        "https://github.com/example-owner/foo"
    )


# ---------------------------------------------------------------------------
# Git push failure
# ---------------------------------------------------------------------------


def test_git_push_failure_stops_pipeline_and_remains_retryable(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    mocks["github_push"].return_value = {
        "status": "failed",
        "error_code": "GH_GIT_ERROR",
        "exit_code": 128,
        "error_message": "connection refused",
    }

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=tmp_path / "state.json",
        raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "GH_GIT_ERROR"
    assert result["checkpoint"] == "git_commit"
    assert result["retryable"] is True
    assert "git_commit" not in result["completed_steps"]


# ---------------------------------------------------------------------------
# dry_run short-circuits
# ---------------------------------------------------------------------------


def test_dry_run_skips_all_external_calls(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        variant="full",
        dry_run=True,
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="agent",
    )
    mocks["github"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    mocks["render_template"].assert_not_called()
    assert result["status"] == "success"
    # Even a dry run carries the slug/variant + scaffolded_by so an agent
    # caller can validate the plan it's about to commit.
    assert result["app_slug"] == "foo"
    assert result["variant"] == "full"
    assert result.get("dry_run") is True


# ---------------------------------------------------------------------------
# scaffolded_by passthrough
# ---------------------------------------------------------------------------


def test_scaffolded_by_recorded_in_state(monkeypatch, tmp_path):
    """The orchestrator must persist scaffolded_by into the state file."""
    _patch_all(monkeypatch, tmp_path, raise_in="template")
    state_path = tmp_path / "out2-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="bar",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            scaffolded_by="agent",
            with_github=False,
            output_dir=tmp_path / "out2",
            state_path=state_path,
        )
    raw = state_path.read_text()
    assert '"scaffolded_by":"agent"' in raw or '"scaffolded_by": "agent"' in raw


# ---------------------------------------------------------------------------
# Success envelope shape (R3)
# ---------------------------------------------------------------------------


def test_success_envelope_has_required_fields(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="A test app",
        variant="full",
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="agent",
    )
    assert result["status"] == "success"
    assert result["schema_version"] == 2
    assert result["app_slug"] == "foo"
    assert result["variant"] == "full"
    assert result["scaffolded_by"] == "agent"
    assert "logto" not in result
    assert result["auth"]["provider"] == "google_oidc"
    assert "github" in result
    assert result["railway"] is None
    # completed_steps records what ran
    assert isinstance(result.get("completed_steps", []), list)
    assert "github" in result["completed_steps"]
    assert "render_validate" in result["completed_steps"]


def test_failure_envelope_has_required_fields(monkeypatch, tmp_path):
    """§R3 failure envelope shape."""
    _patch_all(monkeypatch, tmp_path, raise_in="template")
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    # Exit code is non-zero
    assert exc_info.value.code != 0
    # State file written and includes checkpoint info
    assert state_path.exists()
    envelope = exc_info.value.envelope
    assert envelope["error_code"] == "TEMPLATE_RENDER_FAILED"
    assert envelope["retryable"] is False


# ---------------------------------------------------------------------------
# Render template wires variant + opt-out flags
# ---------------------------------------------------------------------------


def test_render_template_receives_variant(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        variant="lightweight-api",
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    mocks["render_template"].assert_called_once()
    call = mocks["render_template"].call_args
    # variant should be plumbed
    assert call.kwargs.get("variant") == "lightweight-api" or (
        len(call.args) >= 4 and call.args[3] == "lightweight-api"
    )


# ---------------------------------------------------------------------------
# R8: retryable classification on the failure envelope
# ---------------------------------------------------------------------------


def test_fail_default_is_retryable():
    """``_fail`` defaults ``retryable`` to True (backward compatible)."""
    envelope = orchestrator._fail(
        app_slug="foo",
        checkpoint="github",
        exit_code=3,
        error_code="GH_CLI_ERROR",
        error_message="boom",
        completed_steps=[],
        state_path=None,
        state_obj=None,
        raise_on_failure=False,
    )
    assert envelope["retryable"] is True


def test_fail_retryable_false_marks_envelope_non_retryable():
    """A structural failure calls ``_fail(retryable=False)`` → envelope reflects it."""
    envelope = orchestrator._fail(
        app_slug="foo",
        checkpoint="template",
        exit_code=3,
        error_code="TEMPLATE_RENDER_FAILED",
        error_message="broken app",
        completed_steps=[],
        state_path=None,
        state_obj=None,
        raise_on_failure=False,
        retryable=False,
    )
    assert envelope["retryable"] is False


def test_existing_failure_path_envelope_is_retryable_and_schema_valid(monkeypatch, tmp_path):
    """Existing failure paths still serialize a valid FailureEnvelope; retryable defaults True."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    _patch_all(monkeypatch, tmp_path, raise_in="github")
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    # Backward-compat: envelope validates against the schema and is retryable.
    model = FailureEnvelope.model_validate(envelope)
    assert model.retryable is True


# ---------------------------------------------------------------------------
# U1: preflight aborts BEFORE any external call (§R6 / SC4)
# ---------------------------------------------------------------------------


def test_preflight_failure_aborts_before_any_external_call(monkeypatch, tmp_path):
    """A failing preflight returns a non-retryable envelope and NO provider
    method (GitHub / Render validation / template) is ever called."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result={
            "status": "failed",
            "checkpoint": "preflight",
            "error_code": "RENDER_CLI_MISSING",
            "exit_code": 5,
            "error_message": "`render` binary not found on PATH.",
        },
    )
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    # Preflight ran exactly once.
    mocks["preflight"].assert_called_once()
    # NOTHING downstream fired.
    mocks["github"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    mocks["render_template"].assert_not_called()
    # Envelope is schema-valid and non-retryable (structural: nothing created).
    model = FailureEnvelope.model_validate(envelope)
    assert model.error_code == "RENDER_CLI_MISSING"
    assert model.exit_code == 5
    assert model.retryable is False
    assert not (tmp_path / ".bootstrap-state.json").exists()


def test_preflight_failure_raises_systemexit_by_default(monkeypatch, tmp_path):
    """With raise_on_failure=True (default) a preflight failure raises
    SystemExit with the preflight exit code + the envelope stashed."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result={
            "status": "failed",
            "checkpoint": "preflight",
            "error_code": "PREFLIGHT_GH_AUTH_FAILED",
            "exit_code": 2,
            "error_message": "`gh auth status` failed.",
        },
    )
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            output_dir=tmp_path / "out",
            scaffolded_by="manual",
        )
    assert exc_info.value.code == 2
    envelope = getattr(exc_info.value, "envelope", None)
    assert envelope is not None
    assert envelope["error_code"] == "PREFLIGHT_GH_AUTH_FAILED"
    assert envelope["retryable"] is False
    mocks["github"].assert_not_called()
    mocks["render_template"].assert_not_called()


def test_preflight_skipped_on_dry_run(monkeypatch, tmp_path):
    """--dry-run is a plan preview — it must not require live creds, so
    preflight is not consulted."""
    mocks = _patch_all(monkeypatch, tmp_path)
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        dry_run=True,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    assert result["status"] == "success"
    mocks["preflight"].assert_not_called()


def test_preflight_receives_provider_flags(monkeypatch, tmp_path):
    """The orchestrator forwards the with_deploy/with_github opt-outs so
    preflight doesn't demand logins for skipped providers. It passes no
    Logto, keystore, or Railway argument."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        variant="lightweight-api",
        with_github=False,
        with_deploy=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    kwargs = mocks["preflight"].call_args.kwargs
    assert kwargs == {
        "with_deploy": False,
        "with_github": False,
        "with_frontend": False,
        # Every app has a Python backend, so preflight always checks uv.
        "with_uv": True,
    }


def test_structural_failure_path_marks_non_retryable(monkeypatch, tmp_path):
    """A structural failure at a real call site (invalid slug) → retryable False."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    _patch_all(monkeypatch, tmp_path)
    envelope = orchestrator.orchestrate_create_app(
        slug="Bad Slug",  # fails §R5 → structural, non-retryable
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.error_code == "INVALID_SLUG"
    assert model.retryable is False


# ---------------------------------------------------------------------------
# Description and progress
# ---------------------------------------------------------------------------


def test_multiline_description_is_normalized_before_rendering(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)

    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="competitor intelligence, and\n    lead generation",
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )

    copier_data = mocks["render_template"].call_args.kwargs["data"]
    assert copier_data["app_description"] == (
        "competitor intelligence, and lead generation"
    )


@pytest.mark.parametrize("description", ["", "   \n\t "])
def test_blank_description_uses_the_template_default(monkeypatch, tmp_path, description):
    """D4: an omitted or blank --description must not render an empty description."""
    mocks = _patch_all(monkeypatch, tmp_path)

    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description=description,
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )

    copier_data = mocks["render_template"].call_args.kwargs["data"]
    assert copier_data["app_description"] == "A mini-app"
    # GitHub gets the same value as the app.
    assert mocks["github"].call_args.kwargs["description"] == "A mini-app"


def test_default_description_matches_the_copier_default():
    """The orchestrator default and copier.yml must not drift apart."""
    import yaml

    copier_yml = Path(__file__).resolve().parents[2] / "templates" / "mini-app" / "copier.yml"
    config = yaml.safe_load(copier_yml.read_text())
    assert config["app_description"]["default"] == orchestrator.DEFAULT_APP_DESCRIPTION


def test_progress_reports_completed_and_long_running_steps(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    messages: list[str] = []

    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        progress=messages.append,
    )

    joined = "\n".join(messages)
    assert "Logto" not in joined
    assert "Railway" not in joined
    assert "GitHub" in joined
    assert "Validating render.yaml" in joined
    assert "pushing the initial Git commit" in joined


# ---------------------------------------------------------------------------
# Fix #9 — the R8 entropy gate (StateFileEntropyError) must NOT be swallowed by
# the best-effort write_state try/except in _mark / _fail.
# A secret about to hit disk aborts loudly.
# ---------------------------------------------------------------------------


def test_mark_propagates_state_file_entropy_error(monkeypatch, tmp_path):
    """Fix #9: a StateFileEntropyError raised by write_state inside ``_mark``
    propagates instead of being silently swallowed."""
    from agentic_app_bootstrap.bootstrap import state as state_mod

    _patch_all(monkeypatch, tmp_path)

    def _boom(_path, _obj):
        raise state_mod.StateFileEntropyError("high-entropy secret would hit disk")

    monkeypatch.setattr(orchestrator.state, "write_state", _boom)
    with pytest.raises(state_mod.StateFileEntropyError):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=tmp_path / ".bootstrap-state.json",
            scaffolded_by="manual",
        )


# ---------------------------------------------------------------------------
# U7: Render deploy (KTD2, KTD8, KTD11)
# ---------------------------------------------------------------------------


def test_render_auth_block_reports_not_configured(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path)

    assert result["status"] == "success"
    assert result["auth"]["status"] == "not_configured"
    assert result["auth"]["next_step"]
    assert result["railway"] is None
    assert result["deploy_target"] == "render"


def test_render_success_envelope_and_step_order(monkeypatch, tmp_path):
    """Preflight -> template -> uv lock -> pnpm lockfile -> validate ->
    GitHub repo -> push, then a success envelope that points at the
    Blueprint apply link. Both lock steps come before the push, so the
    initial commit holds uv.lock and pnpm-lock.yaml."""
    mocks = _patch_all(monkeypatch, tmp_path)
    manager = mock.Mock()
    manager.attach_mock(mocks["preflight"], "preflight")
    manager.attach_mock(mocks["render_template"], "template")
    manager.attach_mock(mocks["uv_lock"], "uv_lock")
    manager.attach_mock(mocks["lockfile"], "lockfile")
    manager.attach_mock(mocks["render_validate"], "validate")
    manager.attach_mock(mocks["github"], "github")
    manager.attach_mock(mocks["github_push"], "push")

    result = _render_run(tmp_path)

    names = [c[0] for c in manager.mock_calls]
    assert names == [
        "preflight",
        "template",
        "uv_lock",
        "lockfile",
        "validate",
        "github",
        "push",
    ]
    mocks["uv_lock"].assert_called_once_with(tmp_path / "out" / "foo")
    mocks["lockfile"].assert_called_once_with(tmp_path / "out" / "foo")
    assert result["completed_steps"] == [
        "template",
        "uv_lock",
        "lockfile",
        "render_validate",
        "github",
        "git_commit",
    ]
    render_block = result["render"]
    assert render_block["status"] == "awaiting_blueprint_apply"
    assert render_block["validated"] is True
    assert render_block["workspace"] == "My Workspace"
    assert render_block["workspace_id"] == "tea-abc123"
    assert render_block["blueprint_path"] == str(tmp_path / "out" / "foo" / "render.yaml")
    assert render_block["blueprint_url"] == (
        "https://render.com/deploy?repo=https://github.com/example-owner/foo"
    )
    assert not (tmp_path / ".bootstrap-state.json").exists()


def test_render_passes_settings_to_preflight_copier_and_validate(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    _render_run(tmp_path, with_github=False)

    pf_kwargs = mocks["preflight"].call_args.kwargs
    assert pf_kwargs["with_deploy"] is True
    data = mocks["render_template"].call_args.kwargs["data"]
    assert data["deploy_target"] == "render"
    assert data["auth_provider"] == "google"
    assert not {"with_auth", "platform_domain", "logto_endpoint"} & set(data)
    v_args = mocks["render_validate"].call_args
    assert v_args.args[0] == str(tmp_path / "out" / "foo" / "render.yaml")
    assert v_args.args[1] == "tea-abc123"
    assert v_args.kwargs["cwd"] == str(tmp_path / "out" / "foo")


def test_render_failed_validation_creates_no_github_repo(monkeypatch, tmp_path):
    """An invalid Blueprint stops the run before GitHub: no repo, no commit,
    non-retryable, and the state file stays for inspection."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_BLUEPRINT_INVALID",
            "exit_code": 1,
            "error_message": "services[0].plan: unknown plan",
            "retryable": False,
            "errors": [{"path": "services[0].plan", "error": "unknown plan"}],
        },
    )
    result = _render_run(tmp_path, raise_on_failure=False)

    assert result["status"] == "failed"
    assert result["checkpoint"] == "render_validate"
    assert result["error_code"] == "RENDER_BLUEPRINT_INVALID"
    assert result["retryable"] is False
    mocks["github"].assert_not_called()
    mocks["github_push"].assert_not_called()
    assert (tmp_path / ".bootstrap-state.json").exists()


def test_render_transient_validation_failure_is_retryable(monkeypatch, tmp_path):
    """Retryability comes from the wrapper's own classification (5xx)."""
    _patch_all(
        monkeypatch,
        tmp_path,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_VALIDATE_FAILED",
            "exit_code": 1,
            "error_message": "Error: validation request failed with status 503",
            "retryable": True,
        },
    )
    result = _render_run(tmp_path, raise_on_failure=False)
    assert result["error_code"] == "RENDER_VALIDATE_FAILED"
    assert result["retryable"] is True


def test_render_without_github_has_null_blueprint_url_and_next_step(
    monkeypatch, tmp_path
):
    mocks = _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path, with_github=False)

    assert result["status"] == "success"
    mocks["github"].assert_not_called()
    assert result["github"] is None
    assert result["render"]["blueprint_url"] is None
    next_step = result["render"]["next_step"]
    assert "render.com/deploy" in next_step
    assert "New > Blueprint" in next_step


def test_render_without_deploy_skips_render_calls(monkeypatch, tmp_path):
    """with_deploy=False: template still renders, no Render validation."""
    mocks = _patch_all(
        monkeypatch, tmp_path, preflight_result={"status": "success", "checkpoint": "preflight"}
    )
    result = _render_run(tmp_path, with_deploy=False, with_github=False)

    assert result["status"] == "success"
    assert mocks["preflight"].call_args.kwargs["with_deploy"] is False
    mocks["render_validate"].assert_not_called()
    mocks["render_template"].assert_called_once()
    assert result["render"]["validated"] is False
    assert result["render"]["workspace_id"] is None
    assert "render blueprints validate" in result["render"]["next_step"]


def test_render_progress_reports_validate_step(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    seen: list[str] = []
    _render_run(tmp_path, with_github=False, progress=seen.append)
    joined = "\n".join(seen)
    assert "Validating render.yaml" in joined
    assert "Render Blueprint validated" in joined


def test_render_dry_run_names_render_steps_and_runs_no_subprocess(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)

    def _no_subprocess(*args, **kwargs):
        raise AssertionError(f"unexpected subprocess call: {args!r}")

    monkeypatch.setattr("subprocess.run", _no_subprocess)
    result = _render_run(tmp_path, dry_run=True)

    assert result["status"] == "success"
    assert result["dry_run"] is True
    assert result["planned_steps"] == [
        "preflight",
        "template",
        "uv_lock",
        "lockfile",
        "render_validate",
        "github",
        "git_commit",
    ]
    assert result["railway"] is None
    assert result["deploy_target"] == "render"
    assert result["render"]["status"] == "dry_run"
    assert result["auth"]["status"] == "not_configured"
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()
    mocks["uv_lock"].assert_not_called()
    mocks["lockfile"].assert_not_called()


def test_backend_only_app_writes_no_lockfile(monkeypatch, tmp_path):
    """An app without the Expo client has no package.json: no pnpm step,
    and preflight does not ask for pnpm. It still has a Python backend, so
    it still gets uv.lock."""
    mocks = _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path, with_frontend=False)
    assert result["status"] == "success"
    assert "lockfile" not in result["completed_steps"]
    assert "uv_lock" in result["completed_steps"]
    mocks["lockfile"].assert_not_called()
    mocks["uv_lock"].assert_called_once_with(tmp_path / "out" / "foo")
    assert mocks["preflight"].call_args.kwargs["with_frontend"] is False
    assert mocks["preflight"].call_args.kwargs["with_uv"] is True
    dry = _render_run(tmp_path, with_frontend=False, dry_run=True)
    assert "lockfile" not in dry["planned_steps"]
    assert "uv_lock" in dry["planned_steps"]


def test_lockfile_failure_stops_before_github_and_resume_retries_it(
    monkeypatch, tmp_path
):
    """A failed lockfile step creates no GitHub repo, keeps the state file,
    and is retryable. --resume runs the step again and then finishes."""
    mocks = _patch_all(monkeypatch, tmp_path)
    mocks["lockfile"].return_value = {
        "status": "failed",
        "error_code": "PNPM_LOCKFILE_FAILED",
        "exit_code": 4,
        "error_message": "`pnpm install --lockfile-only` timed out after 600s.",
        "retryable": True,
    }
    result = _render_run(tmp_path, raise_on_failure=False)
    assert result["status"] == "failed"
    assert result["checkpoint"] == "lockfile"
    assert result["error_code"] == "PNPM_LOCKFILE_FAILED"
    assert result["exit_code"] == 4
    assert result["retryable"] is True
    mocks["github"].assert_not_called()
    mocks["github_push"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    assert (tmp_path / ".bootstrap-state.json").exists()

    mocks["lockfile"].return_value = {"status": "success", "path": "pnpm-lock.yaml"}
    resumed = _render_run(tmp_path, resume=True)
    assert resumed["status"] == "success"
    assert mocks["render_template"].call_count == 1
    assert mocks["lockfile"].call_count == 2
    assert "lockfile" in resumed["completed_steps"]
    mocks["github_push"].assert_called_once()


def test_uv_lock_failure_stops_before_github_and_resume_retries_it(monkeypatch, tmp_path):
    """A failed uv lock step creates no GitHub repo, keeps the state file,
    and is retryable. --resume runs the step again and then finishes."""
    mocks = _patch_all(monkeypatch, tmp_path)
    mocks["uv_lock"].return_value = {
        "status": "failed",
        "error_code": "UV_LOCKFILE_FAILED",
        "exit_code": 4,
        "error_message": "`uv lock` timed out after 300s.",
        "retryable": True,
    }
    result = _render_run(tmp_path, raise_on_failure=False)
    assert result["status"] == "failed"
    assert result["checkpoint"] == "uv_lock"
    assert result["error_code"] == "UV_LOCKFILE_FAILED"
    assert result["exit_code"] == 4
    assert result["retryable"] is True
    mocks["lockfile"].assert_not_called()
    mocks["github"].assert_not_called()
    mocks["github_push"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    assert (tmp_path / ".bootstrap-state.json").exists()

    mocks["uv_lock"].return_value = {"status": "success", "path": "uv.lock"}
    resumed = _render_run(tmp_path, resume=True)
    assert resumed["status"] == "success"
    assert mocks["render_template"].call_count == 1
    assert mocks["uv_lock"].call_count == 2
    assert "uv_lock" in resumed["completed_steps"]
    mocks["github_push"].assert_called_once()


def test_resume_of_an_old_run_past_the_commit_does_not_write_uv_lock(monkeypatch, tmp_path):
    """A state file from before the uv step has no uv_lock checkpoint. When
    its initial commit is already made, the resume does not write uv.lock,
    because the lock would stay out of that commit."""
    import json

    mocks = _patch_all(monkeypatch, tmp_path)
    mocks["github_push"].return_value = {
        "status": "failed",
        "error_code": "GH_GIT_ERROR",
        "error_message": "push rejected",
    }
    _render_run(tmp_path, raise_on_failure=False)
    # Make the state look like an older run that made its initial commit.
    state_file = tmp_path / ".bootstrap-state.json"
    raw = json.loads(state_file.read_text())
    raw["checkpoints"].pop("uv_lock")
    raw["checkpoints"]["git_commit"] = True
    state_file.write_text(json.dumps(raw))
    mocks["uv_lock"].reset_mock()
    _render_run(tmp_path, resume=True, raise_on_failure=False)
    mocks["uv_lock"].assert_not_called()


def test_resume_after_the_lockfile_step_does_not_run_pnpm_again(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    mocks["github_push"].return_value = {
        "status": "failed",
        "error_code": "GH_GIT_ERROR",
        "error_message": "push rejected",
    }
    failed = _render_run(tmp_path, raise_on_failure=False)
    assert failed["checkpoint"] == "git_commit"
    mocks["github_push"].return_value = {"status": "success"}
    resumed = _render_run(tmp_path, resume=True)
    assert resumed["status"] == "success"
    mocks["lockfile"].assert_called_once()


@pytest.mark.parametrize(
    "extra",
    [
        # A state file older than the auth_provider field: Railway runs were Logto.
        "",
        ', "auth_provider": "logto"',
        ', "auth_provider": "logto", "deploy_target": "render"',
    ],
)
def test_resume_of_a_logto_run_fails_logto_removed_and_keeps_state(
    monkeypatch, tmp_path, extra
):
    """A run that started with Logto cannot resume: this version has no Logto
    code. The refusal comes before preflight, names the final Logto tag, and
    does not change the state file. LOGTO_REMOVED wins over RAILWAY_REMOVED."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"keystore": true, "logto": true}, "resource_ids": {}, '
        f'"last_completed_step": "logto"{extra}}}'
    )
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path)

    result = _render_run(tmp_path, resume=True, raise_on_failure=False)

    assert result["status"] == "failed"
    assert result["error_code"] == "LOGTO_REMOVED"
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    assert orchestrator.FINAL_LOGTO_TAG in result["error_message"]
    assert result["completed_steps"] == ["keystore", "logto"]
    assert str(state_path) in result["error_message"]
    assert "Logto console" in result["error_message"]
    # Only a Railway run can have a Railway project to delete.
    railway_state = '"deploy_target": "render"' not in extra
    assert (
        orchestrator.RAILWAY_MANUAL_DELETE_HINT in result["error_message"]
    ) is railway_state
    assert state_path.read_text() == before
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()
    mocks["render_validate"].assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize(
    ("deploy_target", "auth_provider"),
    [("render", "google"), ("render", None), ("railway", "google")],
    ids=["render-google", "render-no-provider", "railway-google"],
)
def test_resume_of_a_static_dashboard_run_fails_variant_removed(
    monkeypatch, tmp_path, dry_run, deploy_target, auth_provider
):
    """A static-dashboard run cannot resume: as variant full it would render
    a backend over an app that has none. The refusal comes before the dry-run
    preview and preflight, and the state file does not change."""
    payload = {
        "schema_version": 1, "app_slug": "foo", "variant": "static-dashboard",
        "scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z",
        "checkpoints": {"github_repo": True}, "resource_ids": {},
        "last_completed_step": "github_repo", "deploy_target": deploy_target,
        "frontend": "none",
    }
    if auth_provider is not None:
        payload["auth_provider"] = auth_provider
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(json.dumps(payload))
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path)

    result = _render_run(
        tmp_path, resume=True, dry_run=dry_run, raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "VARIANT_REMOVED"
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    assert result["checkpoint"] == "resume"
    assert result["completed_steps"] == ["github_repo"]
    assert orchestrator.FINAL_LOGTO_TAG in result["error_message"]
    assert (
        orchestrator.RAILWAY_MANUAL_DELETE_HINT in result["error_message"]
    ) is (deploy_target == "railway")
    assert state_path.read_text() == before
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize("variant", ["bogus", "static-dashboard"])
def test_invalid_variant_is_user_error_before_preflight(
    monkeypatch, tmp_path, variant, dry_run
):
    """A bad --variant (including the removed static-dashboard) is an R4 user
    error (exit 1). A dry run refuses it too."""
    mocks = _patch_all(monkeypatch, tmp_path)

    result = _render_run(
        tmp_path, variant=variant, dry_run=dry_run, raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "INVALID_VARIANT"
    assert "full | lightweight-api" in result["error_message"]
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()
    assert not (tmp_path / ".bootstrap-state.json").exists()


def test_render_github_failure_after_validation_keeps_state(monkeypatch, tmp_path):
    """A GitHub failure after a good validation is retryable. The saved
    state records the validation and the run can resume."""
    _patch_all(
        monkeypatch,
        tmp_path,
        github_result={
            "status": "failed",
            "error_code": "GH_CLI_ERROR",
            "exit_code": 1,
            "error_message": "gh: network error",
        },
    )
    result = _render_run(tmp_path, raise_on_failure=False)

    assert result["status"] == "failed"
    assert result["checkpoint"] == "github"
    assert result["retryable"] is True
    from agentic_app_bootstrap.bootstrap import state as state_mod

    saved = state_mod.read_state(tmp_path / ".bootstrap-state.json")
    assert saved.checkpoints.get("render_validate") is True
    assert not saved.checkpoints.get("github")


def test_render_resume_before_push_validates_blueprint_again(monkeypatch, tmp_path):
    """#4: until the push is done, a resume validates render.yaml again. The
    file or the active workspace can change between the runs."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"template": true, "render_validate": true}, '
        '"resource_ids": {}, "last_completed_step": "render_validate", '
        '"last_failure_retryable": true, "last_failure_code": "GH_CLI_ERROR", '
        '"deploy_target": "render", "frontend": "expo"}'
    )
    mocks = _patch_all(monkeypatch, tmp_path)
    manager = mock.Mock()
    manager.attach_mock(mocks["render_validate"], "validate")
    manager.attach_mock(mocks["github"], "github")
    manager.attach_mock(mocks["github_push"], "push")

    preview = _render_run(tmp_path, resume=True, dry_run=True)
    mocks["preflight"].assert_not_called()
    assert "setting_locations" not in preview["auth"]
    assert "AUTH_ALLOWED_EMAILS on the service" in preview["auth"]["next_step"]

    result = _render_run(tmp_path, resume=True)

    assert result["status"] == "success"
    names = [c[0] for c in manager.mock_calls]
    assert names == ["validate", "github", "push"]
    mocks["render_template"].assert_not_called()
    assert result["render"]["validated"] is True
    assert result["render"]["workspace_id"] == "tea-abc123"
    assert result["completed_steps"].count("render_validate") == 1
    assert "setting_locations" not in result["auth"]
    assert "AUTH_ALLOWED_EMAILS on the service" in result["auth"]["next_step"]


def test_render_resume_revalidation_failure_stops_before_github(monkeypatch, tmp_path):
    """A resume whose new validation fails creates no GitHub repo."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"template": true, "render_validate": true}, '
        '"resource_ids": {}, "last_completed_step": "render_validate", '
        '"deploy_target": "render", "frontend": "expo"}'
    )
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_BLUEPRINT_INVALID",
            "exit_code": 1,
            "error_message": "services[0].plan: unknown plan",
            "retryable": False,
        },
    )

    result = _render_run(tmp_path, resume=True, raise_on_failure=False)

    assert result["error_code"] == "RENDER_BLUEPRINT_INVALID"
    mocks["github"].assert_not_called()
    mocks["github_push"].assert_not_called()


# ---------------------------------------------------------------------------
# Sign-in provider selection
# ---------------------------------------------------------------------------


def test_every_app_renders_google_sign_in(monkeypatch, tmp_path):
    """Every app gets Google sign-in, with the Expo frontend by default."""
    mocks = _patch_all(monkeypatch, tmp_path)
    _render_run(tmp_path, variant="full")

    copier_data = mocks["render_template"].call_args.kwargs["data"]
    assert copier_data["auth_provider"] == "google"
    assert copier_data["frontend_framework"] == "expo"
    assert copier_data["file_config"] is True
    assert not {"with_auth", "platform_domain", "logto_endpoint"} & set(copier_data)


def test_render_auth_block_names_settings_and_limitations(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path)

    auth = result["auth"]
    assert auth["provider"] == "google_oidc"
    assert auth["status"] == "not_configured"
    assert auth["required_settings"] == [
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "AUTH_ALLOWED_EMAILS",
    ]
    assert any("agent key" in line for line in auth["limitations"])
    assert "/auth/callback" in auth["next_step"]
    assert auth["setting_locations"] == {
        "AUTH_ALLOWED_EMAILS": "config/render.toml:[auth].auth_allowed_emails",
        "APP_BASE_URL": "config/render.toml:[auth].app_base_url",
    }
    # Names only: the block never carries a value for any setting.
    assert "=" not in json.dumps(auth)


def test_render_dry_run_reports_the_same_auth_block(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path)
    real = _render_run(tmp_path)["auth"]
    dry = _render_run(tmp_path, dry_run=True)["auth"]
    assert dry == real


def test_default_output_dir_is_the_checkout_parent():
    """New apps are siblings of the checkout, the folder list-apps scans."""
    from agentic_app_bootstrap import list_apps

    repo_root = Path(orchestrator.__file__).resolve().parents[2]
    assert (repo_root / "templates" / "mini-app" / "copier.yml").is_file()
    assert orchestrator._default_output_dir() == repo_root.parent
    assert orchestrator._default_output_dir() == list_apps._resolve_sibling_root()
    assert orchestrator.default_state_path("foo", None) == (
        repo_root.parent / "foo" / ".bootstrap-state.json"
    )


def _create_app_with_github(tmp_path):
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )


def test_github_owner_defaults_to_the_logged_in_gh_account(monkeypatch, tmp_path):
    """Other people run this CLI: never assume the maintainer's GitHub account."""
    mocks = _patch_all(monkeypatch, tmp_path)
    monkeypatch.delenv("GITHUB_USER", raising=False)
    monkeypatch.setattr(orchestrator.github, "logged_in_login", lambda timeout=15: "friend-user")

    _create_app_with_github(tmp_path)

    assert mocks["github"].call_args.kwargs["name"] == "friend-user/foo"
    assert mocks["render_template"].call_args.kwargs["data"]["github_user"] == "friend-user"


def test_github_user_env_wins_over_the_gh_account(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_USER", "my-org")
    monkeypatch.setattr(orchestrator.github, "logged_in_login", lambda timeout=15: "friend-user")

    _create_app_with_github(tmp_path)

    assert mocks["github"].call_args.kwargs["name"] == "my-org/foo"


def test_unknown_github_owner_passes_a_bare_repo_name(monkeypatch, tmp_path):
    """gh creates a bare name under the logged-in account."""
    mocks = _patch_all(monkeypatch, tmp_path)
    monkeypatch.delenv("GITHUB_USER", raising=False)
    monkeypatch.setattr(orchestrator.github, "logged_in_login", lambda timeout=15: None)

    _create_app_with_github(tmp_path)

    assert mocks["github"].call_args.kwargs["name"] == "foo"
    assert mocks["render_template"].call_args.kwargs["data"]["github_user"] == ""


def test_no_github_run_never_calls_gh_for_the_owner(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    monkeypatch.delenv("GITHUB_USER", raising=False)

    def _fail(timeout=15):
        raise AssertionError("gh must not run with --no-github")

    monkeypatch.setattr(orchestrator.github, "logged_in_login", _fail)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    assert mocks["render_template"].call_args.kwargs["data"]["github_user"] == ""
