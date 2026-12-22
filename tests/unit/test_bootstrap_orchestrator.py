"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.orchestrator`.

The orchestrator wires preflight → github → render/railway → template →
state together. These tests mock every external module and assert:

- Slug validation per spec §R5 exits 1 BEFORE any external call.
- §R14 idempotency + resume: a partial failure leaves the state file with
  the right checkpoints; ``resume=True`` skips already-done steps.
- Failure envelope shape matches §R3.
- ``dry_run=True`` short-circuits before any external call.
- ``scaffolded_by`` is plumbed into the state file.
- A resume of a run that started with Logto fails with ``LOGTO_REMOVED``.
"""

from __future__ import annotations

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


def _patch_all(monkeypatch, tmp_path, *, github_result=None, railway_result=None,
               railway_service_result=None,
               railway_env_result=None, railway_deploy_result=None,
               railway_wait_result=None, raise_in=None,
               preflight_result=None, railway_linked_result=None,
               railway_has_db_result=None, railway_add_db_result=None,
               railway_prod_domain_result=None,
               verify_result=None, render_validate_result=None):
    """Patch every external dependency the orchestrator touches.

    Returns a dict of MagicMock objects keyed by short module name so tests
    can introspect calls/args/counts.

    ``preflight_result`` overrides the stubbed ``run_preflight`` return: by
    default preflight PASSES (so existing tests don't need real creds); pass
    a ``{"status": "failed", ...}`` dict to exercise the preflight-abort path.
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

    # railway
    if railway_result is None:
        railway_result = {
            "status": "success",
            "name": "foo",
            "workspace": "agent-sandbox",
            "project_id": "proj-1",
        }
    if raise_in == "railway":
        railway_mock = mock.MagicMock(
            return_value={
                "status": "failed",
                "error_code": "RAILWAY_AUTH_FAILED",
                "exit_code": 1,
                "error_message": "railway login required",
            }
        )
    else:
        railway_mock = mock.MagicMock(return_value=railway_result)
    monkeypatch.setattr(orchestrator.railway, "create_railway_project", railway_mock)

    # railway.create_railway_service — creates the service inside the freshly
    # init'd project so subsequent set_env_var / deploy have a target. Default
    # success so full-pipeline tests reach env/deploy.
    if railway_service_result is None:
        railway_service_result = {
            "status": "success",
            "service": "foo",
            "service_id": "svc-abc",
        }
    railway_service_mock = mock.MagicMock(return_value=railway_service_result)
    monkeypatch.setattr(
        orchestrator.railway, "create_railway_service", railway_service_mock
    )

    # railway.get_linked_project — the check() helper. Default: NOT linked,
    # so the orchestrator falls through to create_railway_project (init).
    # Tests exercising the adopt-on-resume path pass
    # ``railway_linked_result={"status": "success", "linked": True, ...}``.
    if railway_linked_result is None:
        railway_linked_result = {"status": "success", "linked": False}
    railway_linked_mock = mock.MagicMock(return_value=railway_linked_result)
    monkeypatch.setattr(
        orchestrator.railway, "get_linked_project", railway_linked_mock
    )

    # railway.has_database — the check() helper for the Postgres step. Default:
    # NO existing DB, so the orchestrator falls through to add_database. Tests
    # exercising resume-with-DB pass
    # ``railway_has_db_result={"status": "success", "has_database": True}``.
    if railway_has_db_result is None:
        railway_has_db_result = {"status": "success", "has_database": False}
    railway_has_db_mock = mock.MagicMock(return_value=railway_has_db_result)
    monkeypatch.setattr(orchestrator.railway, "has_database", railway_has_db_mock)

    # railway.add_database — provisions Postgres. Default success so existing
    # full-pipeline tests don't hit real subprocess.
    if railway_add_db_result is None:
        railway_add_db_result = {"status": "success"}
    railway_add_db_mock = mock.MagicMock(return_value=railway_add_db_result)
    monkeypatch.setattr(orchestrator.railway, "add_database", railway_add_db_mock)

    # railway.get_prod_domain — STEP_WIRING capture of the assigned prod domain
    # via `railway domain --json`. Default success so full-pipeline tests reach
    # the CORS + redirect-URI wiring.
    if railway_prod_domain_result is None:
        railway_prod_domain_result = {
            "status": "success",
            "domain": "foo-production.up.railway.app",
        }
    railway_prod_domain_mock = mock.MagicMock(return_value=railway_prod_domain_result)
    monkeypatch.setattr(
        orchestrator.railway, "get_prod_domain", railway_prod_domain_mock
    )

    if railway_env_result is None:
        railway_env_result = {"status": "success", "name": "X"}
    railway_env_mock = mock.MagicMock(return_value=railway_env_result)
    monkeypatch.setattr(orchestrator.railway, "set_env_var", railway_env_mock)

    # railway.link_project — links the app dir to project+service before deploy.
    railway_link_mock = mock.MagicMock(
        return_value={"status": "success", "project_id": "proj-1", "service": "foo"}
    )
    monkeypatch.setattr(orchestrator.railway, "link_project", railway_link_mock)

    if railway_deploy_result is None:
        railway_deploy_result = {"status": "success"}
    railway_deploy_mock = mock.MagicMock(return_value=railway_deploy_result)
    monkeypatch.setattr(orchestrator.railway, "deploy", railway_deploy_mock)

    if railway_wait_result is None:
        railway_wait_result = {"status": "success", "deployment_status": "SUCCESS"}
    railway_wait_mock = mock.MagicMock(return_value=railway_wait_result)
    monkeypatch.setattr(
        orchestrator.railway, "wait_for_deployment", railway_wait_mock, raising=False
    )

    # verify.verify_deployment — STEP_VERIFY final gate (health only). Default
    # SUCCESS so existing full-pipeline tests reach the success/state-delete
    # block instead of hitting the real network. Tests exercising the
    # transient/structural routing pass ``verify_result={"status": ...}``.
    if verify_result is None:
        verify_result = {"status": "success", "auth_checked": False}
    verify_mock = mock.MagicMock(return_value=verify_result)
    monkeypatch.setattr(orchestrator.verify, "verify_deployment", verify_mock)

    # template
    if raise_in == "template":
        render_template_mock = mock.MagicMock(side_effect=RuntimeError("copier blew up"))
    else:
        render_template_mock = mock.MagicMock(return_value=None)
    monkeypatch.setattr(orchestrator.template, "render_template", render_template_mock)

    # preflight — stubbed to PASS by default so existing tests don't need
    # real gh/railway logins. Tests that
    # exercise the abort path pass ``preflight_result={"status": "failed", ...}``.
    if preflight_result is None:
        preflight_result = {"status": "passed", "checkpoint": "preflight"}
    preflight_mock = mock.MagicMock(return_value=preflight_result)
    monkeypatch.setattr(orchestrator.preflight, "run_preflight", preflight_mock)

    # render.validate_blueprint — the Render-target validate step. Patched on
    # the render module itself so it is stubbed however the orchestrator
    # reaches it. Default: the Blueprint is valid.
    from agentic_app_bootstrap.bootstrap import render as render_mod

    if render_validate_result is None:
        render_validate_result = {"status": "success", "valid": True, "plan": {}}
    render_validate_mock = mock.MagicMock(return_value=render_validate_result)
    monkeypatch.setattr(render_mod, "validate_blueprint", render_validate_mock)

    # state — write_state writes a file; we let it actually write to tmp
    return {
        "render_validate": render_validate_mock,
        "preflight": preflight_mock,
        "github": github_mock,
        "github_push": github_push_mock,
        "railway": railway_mock,
        "railway_service": railway_service_mock,
        "railway_linked": railway_linked_mock,
        "railway_has_db": railway_has_db_mock,
        "railway_add_db": railway_add_db_mock,
        "railway_env": railway_env_mock,
        "railway_link": railway_link_mock,
        "railway_deploy": railway_deploy_mock,
        "railway_wait": railway_wait_mock,
        "railway_prod_domain": railway_prod_domain_mock,
        "verify": verify_mock,
        "render_template": render_template_mock,
    }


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
    mocks["github"].assert_not_called()
    mocks["railway"].assert_not_called()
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
        with_railway=False,
        with_github=False,
        scaffolded_by="manual",
        output_dir=output_dir,
        railway_workspace=None,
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
            with_railway=True,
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
    """After the github and railway steps succeeded but a later step
    (Postgres) was still pending, --resume must NOT re-call
    create_github_repo / create_railway_project — it skips straight to the
    remaining steps."""
    mocks = _patch_all(monkeypatch, tmp_path)
    output_dir = tmp_path / "out"
    state_path = tmp_path / ".bootstrap-state.json"
    # Pre-write a state file where every credentialed step completed; only the
    # non-secret Postgres/wiring/deploy/verify steps remain.
    pre_state = BootstrapState(
        app_slug="foo",
        variant="full",
        scaffolded_by="manual",
        created_at=datetime.now(tz=UTC),
        checkpoints={
            "github": True,
            "railway": True,
        },
        resource_ids={
            "railway_project_id": _RW_UUID,
        },
        last_completed_step="railway",
        auth_provider="google",
    )
    from agentic_app_bootstrap.bootstrap import state as state_mod
    state_mod.write_state(state_path, pre_state)

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=True,
        output_dir=output_dir,
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
    )
    assert result["status"] == "success"
    # Credentialed create steps were already done → skipped, not re-run.
    mocks["github"].assert_not_called()
    mocks["railway"].assert_not_called()
    # The still-pending non-secret steps run to completion.
    mocks["railway_add_db"].assert_called_once()
    mocks["verify"].assert_called_once()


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
        with_railway=False,
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=tmp_path / "state.json",
        raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "GH_GIT_ERROR"
    assert result["checkpoint"] == "git_commit"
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
        with_railway=True,
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="agent",
    )
    mocks["github"].assert_not_called()
    mocks["railway"].assert_not_called()
    mocks["render_template"].assert_not_called()
    assert result["status"] == "success"
    # Even a dry run carries the slug/variant + the workspace and
    # scaffolded_by so an agent caller can validate the plan it's about to commit.
    assert result["app_slug"] == "foo"
    assert result["variant"] == "full"
    assert result.get("dry_run") is True


# ---------------------------------------------------------------------------
# scaffolded_by passthrough
# ---------------------------------------------------------------------------


def test_scaffolded_by_recorded_in_state(monkeypatch, tmp_path):
    """The orchestrator must persist scaffolded_by into the state file."""
    _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        scaffolded_by="agent",
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
    )
    # state file is deleted on success → assert by reading the result envelope
    # which mirrors the state we just wrote
    # If the state file was deleted (success), check the returned envelope:
    # The result envelope must include scaffolded_by.
    # Re-run with a forced failure to inspect the persisted state:
    state_path2 = tmp_path / "out2-state.json"
    _patch_all(monkeypatch, tmp_path, raise_in="template")
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="bar",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            scaffolded_by="agent",
            with_railway=False,
            with_github=False,
            output_dir=tmp_path / "out2",
            state_path=state_path2,
        )
    raw = state_path2.read_text()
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
        with_railway=True,
        with_github=True,
        railway_workspace="agent-sandbox",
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
    assert "railway" in result
    assert result["railway"]["workspace"] == "agent-sandbox"
    # completed_steps records what ran
    assert isinstance(result.get("completed_steps", []), list)
    assert "github" in result["completed_steps"]
    assert "railway" in result["completed_steps"]


def test_failure_envelope_has_required_fields(monkeypatch, tmp_path):
    """§R3 failure envelope shape."""
    _patch_all(monkeypatch, tmp_path, raise_in="template")
    state_path = tmp_path / ".bootstrap-state.json"
    captured = {}

    def capture_exit(code):
        captured["code"] = code
        raise SystemExit(code)

    # We rely on the orchestrator raising SystemExit with a non-zero code on
    # terminal failure, and on emitting a failure envelope returned-or-printed
    # before exiting. Smallest contract: the orchestrator must surface the
    # failure shape via the SystemExit exception's args[1] OR via a callback.
    # We check the state file (persistence) and the SystemExit code.
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=False,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    # Exit code is non-zero
    assert exc_info.value.code != 0
    # State file written and includes checkpoint info
    assert state_path.exists()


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
        with_railway=False,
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
        with_railway=False,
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
    method (GitHub / Railway / template) is ever called."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result={
            "status": "failed",
            "checkpoint": "preflight",
            "error_code": "PREFLIGHT_RAILWAY_MISSING",
            "exit_code": 5,
            "error_message": "`railway` binary not found on PATH.",
        },
    )
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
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
    mocks["railway"].assert_not_called()
    mocks["railway_env"].assert_not_called()
    mocks["railway_deploy"].assert_not_called()
    mocks["render_template"].assert_not_called()
    # Envelope is schema-valid and non-retryable (structural: nothing created).
    model = FailureEnvelope.model_validate(envelope)
    assert model.error_code == "PREFLIGHT_RAILWAY_MISSING"
    assert model.exit_code == 5
    assert model.retryable is False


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
    """The orchestrator forwards the with_railway/with_github opt-outs so
    preflight doesn't demand logins for skipped providers. It passes no Logto
    or keystore argument."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        variant="lightweight-api",
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    kwargs = mocks["preflight"].call_args.kwargs
    assert kwargs.get("with_railway") is False
    assert kwargs.get("with_github") is False
    assert set(kwargs) == {
        "deploy_target", "with_deploy", "with_railway", "railway_workspace",
        "railway_project_known", "with_github",
    }


def test_structural_failure_path_marks_non_retryable(monkeypatch, tmp_path):
    """A structural failure at a real call site (invalid slug) → retryable False."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    _patch_all(monkeypatch, tmp_path)
    envelope = orchestrator.orchestrate_create_app(
        slug="Bad Slug",  # fails §R5 → structural, non-retryable
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.error_code == "INVALID_SLUG"
    assert model.retryable is False


# ---------------------------------------------------------------------------
# U3: Railway --json project-ID capture + init idempotency (adopt on resume)
# ---------------------------------------------------------------------------


_RW_UUID = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"


def test_railway_project_id_from_init_persisted_to_state(monkeypatch, tmp_path):
    """R2: the project id parsed from `railway init --json` is persisted into
    ``resource_ids['railway_project_id']``. We force a downstream (deploy)
    failure so the state file survives for inspection."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_result={
            "status": "success",
            "name": "foo",
            "workspace": None,
            "project_id": _RW_UUID,
        },
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    # init (create_railway_project) was called; the check() saw no linked project.
    mocks["railway_linked"].assert_called_once()
    mocks["railway"].assert_called_once()
    raw = state_path.read_text()
    assert "railway_project_id" in raw
    assert _RW_UUID in raw


def test_railway_adopts_existing_linked_project_and_skips_init(monkeypatch, tmp_path):
    """R3 / SC2: when a project is already linked, `railway init` is NOT
    re-run — the orchestrator adopts the existing project and persists its id."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_linked_result={
            "status": "success",
            "linked": True,
            "project_id": _RW_UUID,
            "name": "foo",
            "service_id": None,
        },
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    # check() ran and reported linked → init must be SKIPPED entirely.
    mocks["railway_linked"].assert_called_once()
    mocks["railway"].assert_not_called()
    # Adopted project id is still persisted to state.
    raw = state_path.read_text()
    assert "railway_project_id" in raw
    assert _RW_UUID in raw


def test_railway_linked_project_name_mismatch_fails_non_retryable(monkeypatch, tmp_path):
    """Finding 1 (P0): when the cwd is linked to a DIFFERENT Railway project
    (linked name != slug), the orchestrator must NOT adopt it — it fails loud,
    non-retryable (RAILWAY_PROJECT_MISMATCH), and touches no env/postgres/deploy."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_linked_result={
            "status": "success",
            "linked": True,
            "project_id": _RW_UUID,
            "name": "some-other-app",
            "service_id": None,
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.status == "failed"
    assert model.error_code == "RAILWAY_PROJECT_MISMATCH"
    assert model.retryable is False
    assert model.checkpoint == "railway"
    # init was NOT run, and nothing downstream fired.
    mocks["railway"].assert_not_called()
    mocks["railway_env"].assert_not_called()
    mocks["railway_add_db"].assert_not_called()
    mocks["railway_deploy"].assert_not_called()
    mocks["verify"].assert_not_called()


def test_railway_linked_project_name_none_fails_mismatch(monkeypatch, tmp_path):
    """Finding 1: if the linked project's name can't be determined at all
    (None), it is NOT a confident match → same safe RAILWAY_PROJECT_MISMATCH
    failure rather than adopting an unverifiable project."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_linked_result={
            "status": "success",
            "linked": True,
            "project_id": _RW_UUID,
            "name": None,
            "service_id": None,
        },
    )
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.status == "failed"
    assert model.error_code == "RAILWAY_PROJECT_MISMATCH"
    assert model.retryable is False
    mocks["railway"].assert_not_called()
    mocks["railway_deploy"].assert_not_called()


def test_railway_project_id_uuid_survives_entropy_gate(monkeypatch, tmp_path):
    """R2: a 36-char hyphenated Railway UUID written to state via the normal
    `write_state` path does not trip the R8 high-entropy gate (hyphens split
    it into sub-32-char runs)."""
    import re

    entropy_re = re.compile(r"[A-Za-z0-9+/=_]{32,}")
    _patch_all(
        monkeypatch,
        tmp_path,
        railway_result={
            "status": "success",
            "name": "foo",
            "workspace": None,
            "project_id": _RW_UUID,
        },
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    raw = state_path.read_text()
    assert _RW_UUID in raw  # it was written
    assert entropy_re.findall(raw) == []  # but no high-entropy run tripped


# ---------------------------------------------------------------------------
# Railway service creation + service-targeting. `railway init` makes an EMPTY
# project with NO service; the next `railway variables --set` fails with
# "Project has no services". STEP_RAILWAY must create a service after init, and
# env/wiring/deploy must target it via service=slug.
# ---------------------------------------------------------------------------


def test_railway_creates_service_after_init(monkeypatch, tmp_path):
    """Fresh run: after create_railway_project (init), create_railway_service is
    called exactly once with service=slug so the project has a service."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    mocks["railway"].assert_called_once()  # init
    mocks["railway_service"].assert_called_once()
    assert mocks["railway_service"].call_args.kwargs.get("service") == "foo"


def test_railway_creates_service_on_adopt_path(monkeypatch, tmp_path):
    """When an existing linked project is adopted (init skipped), the service is
    STILL ensured (create_railway_service is idempotent) so env/deploy have a
    target."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_linked_result={
            "status": "success",
            "linked": True,
            "project_id": _RW_UUID,
            "name": "foo",
            "service_id": None,
        },
    )
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    mocks["railway"].assert_not_called()  # init skipped (adopted)
    mocks["railway_service"].assert_called_once()
    assert mocks["railway_service"].call_args.kwargs.get("service") == "foo"


def test_railway_service_failure_is_retryable(monkeypatch, tmp_path):
    """A create_railway_service failure routes through _fail as retryable
    (transient) and does NOT mark STEP_RAILWAY done."""
    _patch_all(
        monkeypatch,
        tmp_path,
        railway_service_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "service boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    envelope = exc_info.value.envelope  # type: ignore[attr-defined]
    assert envelope["checkpoint"] == "railway"
    assert envelope["retryable"] is True
    raw = state_path.read_text()
    assert '"railway":true' not in raw
    assert '"railway": true' not in raw


def test_railway_env_calls_pass_service(monkeypatch, tmp_path):
    """STEP_RAILWAY_ENV must target the app's service via service=slug on every
    set_env_var call (required once the project has app + Postgres services)."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    assert mocks["railway_env"].call_count > 0
    for c in mocks["railway_env"].call_args_list:
        assert c.kwargs.get("service") == "foo"


def test_railway_deploy_targets_project_service_and_app_dir(monkeypatch, tmp_path):
    """STEP_RAILWAY_DEPLOY must deploy the rendered app dir to the project +
    service EXPLICITLY (path + project_id + service), so `railway up` doesn't
    depend on a per-directory link the app dir doesn't have."""
    mocks = _patch_all(monkeypatch, tmp_path)
    output_dir = tmp_path / "out"
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=output_dir,
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    # STEP_RAILWAY_DEPLOY links the app dir first, then deploys from it.
    mocks["railway_link"].assert_called_once()
    link_kwargs = mocks["railway_link"].call_args.kwargs
    assert link_kwargs.get("service") == "foo"
    assert str(link_kwargs.get("cwd")) == str(output_dir / "foo")
    assert link_kwargs.get("project_id")  # from the (mocked) railway init result

    mocks["railway_deploy"].assert_called_once()
    kwargs = mocks["railway_deploy"].call_args.kwargs
    assert kwargs.get("service") == "foo"
    # Deploy runs FROM the linked app dir (cwd), no -p/-e/path.
    assert str(kwargs.get("cwd")) == str(output_dir / "foo")


def test_all_railway_provisioning_targets_app_dir(monkeypatch, tmp_path):
    """Every directory-scoped Railway command must use the per-app directory.

    In particular, ``railway init`` links its cwd. Letting any provisioning
    call inherit the agentic-core process cwd contaminates the bootstrap repo
    and makes the next app adopt or reject the previous app's project.
    """
    mocks = _patch_all(monkeypatch, tmp_path)
    output_dir = tmp_path / "out"
    app_dir = output_dir / "foo"

    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=output_dir,
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )

    single_call_mocks = (
        mocks["railway_linked"],
        mocks["railway"],
        mocks["railway_service"],
        mocks["railway_has_db"],
        mocks["railway_add_db"],
        mocks["railway_prod_domain"],
        mocks["railway_link"],
        mocks["railway_deploy"],
        mocks["railway_wait"],
    )
    for railway_mock in single_call_mocks:
        assert railway_mock.call_args.kwargs.get("cwd") == str(app_dir)

    assert mocks["railway_env"].call_args_list
    for call in mocks["railway_env"].call_args_list:
        assert call.kwargs.get("cwd") == str(app_dir)


def test_multiline_description_is_normalized_before_rendering(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)

    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="competitor intelligence, and\n    lead generation",
        with_railway=False,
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
        with_railway=False,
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
        with_railway=True,
        with_github=True,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        progress=messages.append,
    )

    assert not any("Logto" in message for message in messages)
    assert any("GitHub" in message for message in messages)
    assert any("Postgres" in message for message in messages)
    assert any("Waiting for Railway" in message for message in messages)
    assert any("verification passed" in message.lower() for message in messages)


def test_failed_railway_build_stops_before_health_verification(monkeypatch, tmp_path):
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_wait_result={
            "status": "failed",
            "error_code": "RAILWAY_DEPLOY_FAILED",
            "error_message": "Railway deployment reached FAILED",
        },
    )

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert result["error_code"] == "RAILWAY_DEPLOY_FAILED"
    mocks["verify"].assert_not_called()


def test_wiring_get_prod_domain_passes_service(monkeypatch, tmp_path):
    """STEP_WIRING captures the domain for the app's service via service=slug."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    mocks["railway_prod_domain"].assert_called_once()
    assert mocks["railway_prod_domain"].call_args.kwargs.get("service") == "foo"


def test_railway_service_id_persisted_to_state(monkeypatch, tmp_path):
    """The captured service id is persisted into resource_ids (IDs only). Force a
    downstream deploy failure so the state file survives for inspection."""
    _patch_all(
        monkeypatch,
        tmp_path,
        railway_service_result={
            "status": "success",
            "service": "foo",
            "service_id": "svc-xyz",
        },
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    raw = state_path.read_text()
    assert "railway_service_id" in raw
    assert "svc-xyz" in raw


# ---------------------------------------------------------------------------
# U5: Postgres provisioning step (STEP_POSTGRES) — gated on with_db, runs after
# STEP_RAILWAY_ENV, find-before-add so a resume never provisions a second DB,
# and never writes the secret-shaped DATABASE_URL to state.
# ---------------------------------------------------------------------------


def test_postgres_provisioned_when_with_db_and_no_existing_db(monkeypatch, tmp_path):
    """R4/SC3: with_db=True and no existing DB → add_database is called once."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_db=True,
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    # check() ran and saw no DB → add_database fired exactly once.
    mocks["railway_has_db"].assert_called_once()
    mocks["railway_add_db"].assert_called_once()
    # STEP_POSTGRES must also set the DATABASE_URL reference on the APP service
    # (Railway does NOT auto-inject it) — live-surfaced: without this the app
    # boots with no DATABASE_URL and crashes.
    db_ref_calls = [
        c
        for c in mocks["railway_env"].call_args_list
        if c.args and c.args[0] == "DATABASE_URL"
    ]
    assert len(db_ref_calls) == 1
    assert db_ref_calls[0].args[1] == "${{Postgres.DATABASE_URL}}"
    assert db_ref_calls[0].kwargs.get("service") == "foo"


def test_postgres_skipped_when_with_db_false(monkeypatch, tmp_path):
    """with_db=False → STEP_POSTGRES skipped entirely: no check, no add."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_db=False,
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    mocks["railway_has_db"].assert_not_called()
    mocks["railway_add_db"].assert_not_called()


def test_postgres_resume_with_existing_db_skips_add(monkeypatch, tmp_path):
    """SC2/Risk R-c: check() sees an existing DB → add_database is NOT called
    (no second Postgres on resume)."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_has_db_result={"status": "success", "has_database": True},
    )
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_db=True,
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    mocks["railway_has_db"].assert_called_once()
    mocks["railway_add_db"].assert_not_called()


def test_postgres_add_failure_is_retryable_and_step_not_marked(monkeypatch, tmp_path):
    """A transient `railway add` failure routes through _fail as retryable and
    does NOT mark STEP_POSTGRES done, so --resume re-attempts."""
    _patch_all(
        monkeypatch,
        tmp_path,
        railway_add_db_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "add boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_db=True,
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    envelope = exc_info.value.envelope  # type: ignore[attr-defined]
    assert envelope["status"] == "failed"
    assert envelope["checkpoint"] == "postgres"
    assert envelope["retryable"] is True
    raw = state_path.read_text()
    # STEP_POSTGRES must NOT be marked done — it failed.
    assert '"postgres":true' not in raw
    assert '"postgres": true' not in raw


def test_postgres_marker_persisted_not_database_url(monkeypatch, tmp_path):
    """Entropy gate: a non-secret marker records that Postgres was provisioned,
    but no DATABASE_URL / secret-shaped connection string is ever written to
    state. We force a downstream (deploy) failure so the state file survives."""
    import re

    _patch_all(
        monkeypatch,
        tmp_path,
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_db=True,
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    raw = state_path.read_text()
    # A marker records provisioning happened...
    assert "railway_postgres" in raw
    # ...but no connection string / DATABASE_URL leaked into state.
    assert "DATABASE_URL" not in raw
    assert "postgres://" not in raw
    # And the entropy gate still holds (no 32+ char high-entropy run).
    entropy_re = re.compile(r"[A-Za-z0-9+/=_]{32,}")
    assert entropy_re.findall(raw) == []


# ---------------------------------------------------------------------------
# U6: STEP_WIRING — prod-domain CORS (R4 / SC3).
# Runs after STEP_POSTGRES, before STEP_TEMPLATE/deploy, so the deployed app is
# correct on first request. Domain captured via `railway domain --json` (never
# decorated stdout).
# ---------------------------------------------------------------------------


def _railway_env_names(mocks) -> set:
    return {
        c.kwargs.get("name") or (c.args[0] if c.args else None)
        for c in mocks["railway_env"].call_args_list
    }


def test_wiring_sets_no_cors_or_sign_in_variable(monkeypatch, tmp_path):
    """R4/SC3: STEP_WIRING captures the prod domain. A new app reads CORS
    from config/railway.toml (file config), so only DATABASE_URL is pushed:
    no CORS_ORIGINS and no sign-in variable reaches the Railway service."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        description="x",
        variant="full",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    # Prod domain captured via --json helper (no decorated-stdout parsing).
    mocks["railway_prod_domain"].assert_called_once()
    assert _railway_env_names(mocks) == {"DATABASE_URL"}


def test_wiring_resume_of_an_env_config_app_sets_cors(monkeypatch, tmp_path):
    """A resumed Google app rendered before file config has no
    config/railway.toml, so it still gets CORS_ORIGINS as a variable."""
    app_dir = tmp_path / "out" / "foo"
    app_dir.mkdir(parents=True)
    (app_dir / ".copier-answers.yml").write_text("auth_provider: google\n")
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(json.dumps({
        "app_slug": "foo",
        "variant": "full",
        "scaffolded_by": "manual",
        "created_at": "2026-11-01T00:00:00Z",
        "checkpoints": {"preflight": True, "template": True},
        "last_completed_step": "template",
        "deploy_target": "railway",
        "auth_provider": "google",
        "frontend": "none",
    }))
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        description="x",
        with_frontend=False,
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
    )

    cors_calls = [
        c for c in mocks["railway_env"].call_args_list
        if (c.kwargs.get("name") or (c.args[0] if c.args else None)) == "CORS_ORIGINS"
    ]
    assert len(cors_calls) == 1
    cors_value = cors_calls[0].kwargs.get("value") or cors_calls[0].args[1]
    assert cors_value == "https://foo-production.up.railway.app"
    assert _railway_env_names(mocks) == {"DATABASE_URL", "CORS_ORIGINS"}


def test_wiring_records_domain_in_state(monkeypatch, tmp_path):
    """The (non-secret) hostname is recorded in resource_ids. Force a downstream
    deploy failure so the state file survives for inspection."""
    import re

    _patch_all(
        monkeypatch,
        tmp_path,
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    raw = state_path.read_text()
    assert "railway_domain" in raw
    assert "foo-production.up.railway.app" in raw
    # Hostname is entropy-gate safe.
    entropy_re = re.compile(r"[A-Za-z0-9+/=_]{32,}")
    assert entropy_re.findall(raw) == []


def test_wiring_skipped_when_no_railway(monkeypatch, tmp_path):
    """No Railway → no prod domain exists → STEP_WIRING is skipped entirely."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    mocks["railway_prod_domain"].assert_not_called()


def test_wiring_domain_capture_failure_is_retryable(monkeypatch, tmp_path):
    """A failed `railway domain` capture is transient → retryable, step not marked."""
    _patch_all(
        monkeypatch,
        tmp_path,
        railway_prod_domain_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "domain boom",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    envelope = exc_info.value.envelope  # type: ignore[attr-defined]
    assert envelope["checkpoint"] == "wiring"
    assert envelope["retryable"] is True
    raw = state_path.read_text()
    assert '"wiring":true' not in raw
    assert '"wiring": true' not in raw


# ---------------------------------------------------------------------------
# U7: STEP_VERIFY — final health + auth gate (R5 / R8 / KTD6).
# Runs AFTER STEP_RAILWAY_DEPLOY and BEFORE the success/state-delete. Only on
# verify success does the run reach state deletion. Structural verify failure
# (auth 401) → non-retryable so --resume refuses to loop on a broken app;
# transient failure (health never up) → retryable so resume re-checks later.
# ---------------------------------------------------------------------------


def test_verify_runs_after_deploy_and_deletes_state_on_success(monkeypatch, tmp_path):
    """Happy path: verify is called once after deploy; on success the state
    file is deleted (run completes)."""
    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
    )
    assert result["status"] == "success"
    mocks["railway_deploy"].assert_called_once()
    mocks["verify"].assert_called_once()
    # verify comes AFTER deploy: base_url is derived from the persisted domain.
    base_url = mocks["verify"].call_args.args[0]
    assert base_url == "https://foo-production.up.railway.app"
    assert "verify" in result["completed_steps"]
    # Success path deletes the state file.
    assert not state_path.exists()


def test_verify_checks_health_only(monkeypatch, tmp_path):
    """Verify gets only the prod base URL: there is no app token to mint, so
    sign-in is not checked and the envelope says so."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
    )
    assert mocks["verify"].call_args.args == ("https://foo-production.up.railway.app",)
    assert mocks["verify"].call_args.kwargs == {}


def test_verify_structural_failure_is_non_retryable(monkeypatch, tmp_path):
    """R8/KTD6: a STRUCTURAL verify failure (auth rejected) → non-retryable so
    --resume refuses; state file survives, STEP_VERIFY not marked done."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    _patch_all(
        monkeypatch,
        tmp_path,
        verify_result={
            "status": "structural",
            "error_code": "VERIFY_AUTH_REJECTED",
            "message": "deployed app rejected a valid app token (401)",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.checkpoint == "verify"
    assert model.error_code == "VERIFY_AUTH_REJECTED"
    assert model.retryable is False
    # State survives for inspection; STEP_VERIFY NOT marked done.
    assert state_path.exists()
    raw = state_path.read_text()
    assert '"verify":true' not in raw
    assert '"verify": true' not in raw


def test_verify_transient_failure_is_retryable(monkeypatch, tmp_path):
    """R5/KTD6: a TRANSIENT verify failure (health never 200 in bound) →
    retryable so --resume re-checks later (slow rollout). Step not marked."""
    _patch_all(
        monkeypatch,
        tmp_path,
        verify_result={
            "status": "transient",
            "error_code": "VERIFY_HEALTH_UNAVAILABLE",
            "message": "/health never returned 200 within the bound",
        },
    )
    state_path = tmp_path / ".bootstrap-state.json"
    with pytest.raises(SystemExit) as exc_info:
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    envelope = exc_info.value.envelope  # type: ignore[attr-defined]
    assert envelope["checkpoint"] == "verify"
    assert envelope["retryable"] is True
    raw = state_path.read_text()
    assert '"verify":true' not in raw
    assert '"verify": true' not in raw


def test_verify_skipped_when_no_railway(monkeypatch, tmp_path):
    """No Railway → nothing deployed → STEP_VERIFY is skipped entirely."""
    mocks = _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    mocks["verify"].assert_not_called()


def test_verify_runs_after_deploy_marked_done(monkeypatch, tmp_path):
    """Integration: verify runs only after the deploy step is marked done —
    a deploy failure short-circuits before verify is ever reached."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        railway_deploy_result={
            "status": "failed",
            "error_code": "RAILWAY_CLI_ERROR",
            "exit_code": 1,
            "error_message": "deploy boom",
        },
    )
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_railway=True,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=tmp_path / ".bootstrap-state.json",
            scaffolded_by="manual",
        )
    # Deploy failed → verify never runs.
    mocks["verify"].assert_not_called()


# ---------------------------------------------------------------------------
# Fix 4 (P2): STEP_VERIFY must not silently mark done when with_railway=True
# but no prod domain is recorded — that is the silent-success class R5 kills.
# ---------------------------------------------------------------------------


def test_verify_no_domain_fails_loud_non_retryable(monkeypatch, tmp_path):
    """Fix 4: with_railway=True but no ``railway_domain`` in state → verify must
    NOT fall through and mark itself done without any health/auth check. It
    fails loud, non-retryable (no prod domain to verify against)."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    # Everything through deploy is done; verify is the only pending step. Crucially
    # resource_ids has NO railway_domain (models a state where wiring's domain
    # persistence was lost / never happened).
    pre_state = BootstrapState(
        app_slug="foo",
        variant="full",
        scaffolded_by="manual",
        created_at=datetime.now(tz=UTC),
        checkpoints={
            "railway": True,
            "postgres": True,
            "wiring": True,
            "template": True,
            "railway_deploy": True,
        },
        resource_ids={"railway_project_id": _RW_UUID},  # NOTE: no railway_domain
        last_completed_step="railway_deploy",
        auth_provider="google",
    )
    from agentic_app_bootstrap.bootstrap import state as state_mod
    state_mod.write_state(state_path, pre_state)

    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.checkpoint == "verify"
    assert model.error_code == "VERIFY_NO_DOMAIN"
    assert model.retryable is False
    # No probe was attempted, and verify was NOT marked done.
    mocks["verify"].assert_not_called()
    raw = state_path.read_text()
    assert '"verify":true' not in raw and '"verify": true' not in raw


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
            with_railway=False,
            with_github=False,
            output_dir=tmp_path / "out",
            state_path=tmp_path / ".bootstrap-state.json",
            scaffolded_by="manual",
        )


# ---------------------------------------------------------------------------
# Fix #3 — a resumed health-only verify must NOT present itself as fully
# auth-verified. auth_checked=False is surfaced in what the orchestrator records.
# ---------------------------------------------------------------------------


def test_resume_health_only_verify_reports_auth_not_checked(monkeypatch, tmp_path):
    """A resumed run reaches verify, which checks health only, so the success
    envelope reports auth_checked False."""
    state_path = tmp_path / ".bootstrap-state.json"
    pre_state = BootstrapState(
        app_slug="foo",
        variant="full",
        scaffolded_by="manual",
        created_at=datetime.now(tz=UTC),
        checkpoints={
            "railway": True,
            "postgres": True,
            "wiring": True,
            "template": True,
            "railway_deploy": True,
        },
        resource_ids={
            "railway_project_id": _RW_UUID,
            "railway_domain": "foo-production.up.railway.app",
        },
        last_completed_step="railway_deploy",
        auth_provider="google",
    )
    from agentic_app_bootstrap.bootstrap import state as state_mod
    state_mod.write_state(state_path, pre_state)

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        verify_result={"status": "success", "auth_checked": False},
    )
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
    )
    assert result["status"] == "success"
    mocks["verify"].assert_called_once_with("https://foo-production.up.railway.app")
    # The run is honest that auth was NOT re-checked.
    assert result["verify"]["auth_checked"] is False


# ---------------------------------------------------------------------------
# U7: Render deploy target (KTD2, KTD8, KTD11, KTD12)
# ---------------------------------------------------------------------------

_RENDER_PREFLIGHT_OK = {
    "status": "success",
    "checkpoint": "preflight",
    "render_workspace_id": "tea-abc123",
    "render_workspace_name": "My Workspace",
}

#: Every Railway-provider mock in ``_patch_all``.
_RAILWAY_MOCKS = (
    "railway",
    "railway_service",
    "railway_linked",
    "railway_has_db",
    "railway_add_db",
    "railway_env",
    "railway_link",
    "railway_deploy",
    "railway_wait",
    "railway_prod_domain",
    "verify",
)

def _render_run(tmp_path, **overrides):
    kwargs = {
        "slug": "foo",
        "description": "x",
        "deploy_target": "render",
        "output_dir": tmp_path / "out",
        "state_path": tmp_path / ".bootstrap-state.json",
        "scaffolded_by": "manual",
    }
    kwargs.update(overrides)
    return orchestrator.orchestrate_create_app(**kwargs)


def test_render_target_never_touches_railway(monkeypatch, tmp_path):
    """Render target with the default with_railway: no Railway call. Auth is
    reported as not configured."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path)

    assert result["status"] == "success"
    for name in _RAILWAY_MOCKS:
        mocks[name].assert_not_called()
    assert result["auth"]["status"] == "not_configured"
    assert result["auth"]["next_step"]
    assert result["railway"] is None
    assert result["deploy_target"] == "render"


def test_render_target_success_envelope_and_step_order(monkeypatch, tmp_path):
    """Preflight -> template -> validate -> GitHub repo -> push, then a
    success envelope that points at the Blueprint apply link."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    manager = mock.Mock()
    manager.attach_mock(mocks["preflight"], "preflight")
    manager.attach_mock(mocks["render_template"], "template")
    manager.attach_mock(mocks["render_validate"], "validate")
    manager.attach_mock(mocks["github"], "github")
    manager.attach_mock(mocks["github_push"], "push")

    result = _render_run(tmp_path)

    names = [c[0] for c in manager.mock_calls]
    assert names == ["preflight", "template", "validate", "github", "push"]
    assert result["completed_steps"] == [
        "template",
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


def test_render_target_passes_target_to_preflight_copier_and_validate(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    _render_run(tmp_path, with_github=False)

    pf_kwargs = mocks["preflight"].call_args.kwargs
    assert pf_kwargs["deploy_target"] == "render"
    assert pf_kwargs["with_deploy"] is True
    data = mocks["render_template"].call_args.kwargs["data"]
    assert data["deploy_target"] == "render"
    assert data["auth_provider"] == "google"
    assert not {"with_auth", "platform_domain", "logto_endpoint"} & set(data)
    v_args = mocks["render_validate"].call_args
    assert v_args.args[0] == str(tmp_path / "out" / "foo" / "render.yaml")
    assert v_args.args[1] == "tea-abc123"
    assert v_args.kwargs["cwd"] == str(tmp_path / "out" / "foo")


def test_render_target_failed_validation_creates_no_github_repo(monkeypatch, tmp_path):
    """An invalid Blueprint stops the run before GitHub: no repo, no commit,
    non-retryable, and the state file stays for inspection."""
    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result=_RENDER_PREFLIGHT_OK,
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


def test_render_target_transient_validation_failure_is_retryable(monkeypatch, tmp_path):
    """Retryability comes from the wrapper's own classification (5xx)."""
    _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result=_RENDER_PREFLIGHT_OK,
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


def test_render_target_without_github_has_null_blueprint_url_and_next_step(
    monkeypatch, tmp_path
):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, with_github=False)

    assert result["status"] == "success"
    mocks["github"].assert_not_called()
    assert result["github"] is None
    assert result["render"]["blueprint_url"] is None
    next_step = result["render"]["next_step"]
    assert "render.com/deploy" in next_step
    assert "New > Blueprint" in next_step


def test_render_target_without_deploy_skips_render_calls(monkeypatch, tmp_path):
    """with_deploy=False: template still renders, no Render validation."""
    mocks = _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path, with_deploy=False, with_github=False)

    assert result["status"] == "success"
    assert mocks["preflight"].call_args.kwargs["with_deploy"] is False
    mocks["render_validate"].assert_not_called()
    mocks["render_template"].assert_called_once()
    assert result["render"]["validated"] is False
    assert result["render"]["workspace_id"] is None


def test_render_progress_reports_validate_step(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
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
        "render_validate",
        "github",
        "git_commit",
    ]
    assert result["railway"] is None
    assert result["render"]["status"] == "dry_run"
    assert result["auth"]["status"] == "not_configured"
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()


def test_new_state_records_deploy_target(monkeypatch, tmp_path):
    _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result=_RENDER_PREFLIGHT_OK,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_BLUEPRINT_INVALID",
            "exit_code": 1,
            "error_message": "bad",
            "retryable": False,
        },
    )
    _render_run(tmp_path, raise_on_failure=False)
    from agentic_app_bootstrap.bootstrap import state as state_mod

    saved = state_mod.read_state(tmp_path / ".bootstrap-state.json")
    assert saved.deploy_target == "render"
    assert saved.auth_provider == "google"


@pytest.mark.parametrize(
    ("extra", "target"),
    [
        # A state file older than the auth_provider field: Railway runs were Logto.
        ("", "railway"),
        ("", "render"),
        (', "auth_provider": "logto"', "railway"),
        (', "auth_provider": "logto", "deploy_target": "render"', "render"),
    ],
)
def test_resume_of_a_logto_run_fails_logto_removed_and_keeps_state(
    monkeypatch, tmp_path, extra, target
):
    """A run that started with Logto cannot resume: this version has no Logto
    code. The refusal comes before preflight, names the final Logto tag, and
    does not change the state file."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"keystore": true, "logto": true}, "resource_ids": {}, '
        f'"last_completed_step": "logto"{extra}}}'
    )
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, deploy_target=target, resume=True, raise_on_failure=False
    )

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
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, deploy_target=deploy_target, resume=True, dry_run=dry_run,
        raise_on_failure=False,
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


@pytest.mark.parametrize(
    ("recorded", "requested"), [("railway", "render"), ("render", "railway")]
)
def test_resume_target_mismatch_fails_before_preflight(
    monkeypatch, tmp_path, recorded, requested
):
    """The mismatch shows before the other target's preflight checks can
    fail with an unrelated CLI or credential error."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_path.write_text(
        '{"schema_version": 1, "app_slug": "foo", "variant": "full", '
        '"scaffolded_by": "manual", "created_at": "2026-11-01T00:00:00Z", '
        '"checkpoints": {"template": true}, "resource_ids": {}, '
        f'"last_completed_step": "template", "deploy_target": "{recorded}", '
        '"auth_provider": "google", "frontend": "none"}'
    )
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, deploy_target=requested, resume=True, raise_on_failure=False
    )

    assert result["error_code"] == "DEPLOY_TARGET_MISMATCH"
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    assert result["completed_steps"] == ["template"]
    mocks["preflight"].assert_not_called()
    assert state_path.read_text() == before


@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "dry-run"])
@pytest.mark.parametrize("variant", ["bogus", "static-dashboard"])
@pytest.mark.parametrize("target", ["render", "railway"])
def test_invalid_variant_is_user_error_before_preflight(
    monkeypatch, tmp_path, target, variant, dry_run
):
    """A bad --variant (including the removed static-dashboard) is an R4 user
    error (exit 1) on every target. A dry run refuses it too."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, deploy_target=target, variant=variant, dry_run=dry_run,
        raise_on_failure=False,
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
        preflight_result=_RENDER_PREFLIGHT_OK,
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
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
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
        preflight_result=_RENDER_PREFLIGHT_OK,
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


def test_default_arguments_keep_railway_envelope(monkeypatch, tmp_path):
    """KTD12: the default Python API stays on Railway and its envelope keeps
    the railway block."""
    mocks = _patch_all(monkeypatch, tmp_path)
    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        railway_workspace="agent-sandbox",
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
    )
    assert result["status"] == "success"
    assert result["railway"]["workspace"] == "agent-sandbox"
    assert result["deploy_target"] == "railway"
    mocks["render_validate"].assert_not_called()
    assert mocks["preflight"].call_args.kwargs["deploy_target"] == "railway"
    assert mocks["render_template"].call_args.kwargs["data"]["deploy_target"] == "railway"


# ---------------------------------------------------------------------------
# Sign-in provider selection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["render", "railway"])
def test_every_target_renders_google_sign_in(monkeypatch, tmp_path, target):
    """Every app gets Google sign-in, with the Expo frontend by default."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    _render_run(tmp_path, deploy_target=target, variant="full")

    copier_data = mocks["render_template"].call_args.kwargs["data"]
    assert copier_data["auth_provider"] == "google"
    assert copier_data["frontend_framework"] == "expo"
    assert not {"with_auth", "platform_domain", "logto_endpoint"} & set(copier_data)


def test_render_auth_block_names_settings_and_limitations(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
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
    # Names only: the block never carries a value for any setting.
    assert "=" not in json.dumps(auth)


def test_render_dry_run_reports_the_same_auth_block(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    real = _render_run(tmp_path)["auth"]
    dry = _render_run(tmp_path, dry_run=True)["auth"]
    assert dry == real


def test_railway_run_reports_google_sign_in(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path)
    result = _render_run(tmp_path, deploy_target="railway")

    assert result["status"] == "success"
    mocks["railway_deploy"].assert_called_once()
    assert result["verify"] == {"auth_checked": False}
    assert result["auth"]["provider"] == "google_oidc"
    assert "logto" not in result
    assert "APP_BASE_URL" not in result["auth"]["required_settings"]
    assert result["auth"]["setting_locations"]["APP_BASE_URL"].startswith("config/railway.toml")
    assert mocks["render_template"].call_args.kwargs["data"]["file_config"] is True
    assert mocks["render_template"].call_args.kwargs["data"]["auth_provider"] == "google"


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
        with_railway=False,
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
        with_railway=False,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
    )
    assert mocks["render_template"].call_args.kwargs["data"]["github_user"] == ""


@pytest.mark.parametrize("workspace", [None, "agent-sandbox"])
def test_railway_workspace_reaches_preflight(monkeypatch, tmp_path, workspace):
    """Preflight needs the --railway-workspace value to decide whether an
    account with several workspaces can run without a prompt."""
    _patch_all(monkeypatch, tmp_path)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_railway=True,
        with_github=False,
        output_dir=tmp_path / "out",
        scaffolded_by="manual",
        railway_workspace=workspace,
    )
    kwargs = orchestrator.preflight.run_preflight.call_args.kwargs
    assert kwargs["railway_workspace"] == workspace


def _write_railway_state(path, **kwargs):
    from agentic_app_bootstrap.bootstrap import state as state_mod

    fields = dict(
        app_slug="foo",
        variant="full",
        scaffolded_by="manual",
        created_at=datetime.now(tz=UTC),
        checkpoints={"github": True},
        resource_ids={},
        last_completed_step="github",
        deploy_target="railway",
        auth_provider="google",
    )
    fields.update(kwargs)
    state_mod.write_state(path, BootstrapState(**fields))


def test_resume_without_a_workspace_reuses_the_recorded_one(monkeypatch, tmp_path):
    """A workspace given only as a flag on the first run need not be typed again."""
    _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    _write_railway_state(state_path, railway_workspace="First WS")
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        resume=True,
        raise_on_failure=False,
    )
    kwargs = orchestrator.preflight.run_preflight.call_args.kwargs
    assert kwargs["railway_workspace"] == "First WS"
    assert kwargs["railway_project_known"] is False


def test_resume_after_the_railway_step_needs_no_workspace(monkeypatch, tmp_path):
    """Older state files have no workspace. When the project exists, no
    `railway init` runs, so preflight must not ask for one."""
    _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    _write_railway_state(
        state_path,
        checkpoints={"github": True, "railway": True},
        resource_ids={"railway_project_id": "proj-1"},
        last_completed_step="railway",
    )
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        resume=True,
        raise_on_failure=False,
    )
    kwargs = orchestrator.preflight.run_preflight.call_args.kwargs
    assert kwargs["railway_workspace"] is None
    assert kwargs["railway_project_known"] is True


@pytest.mark.parametrize(("given", "expected"), [("  ", None), (" Beta ", "Beta")])
def test_railway_workspace_is_stripped_once(monkeypatch, tmp_path, given, expected):
    """Preflight and `railway init -w` must see the same value."""
    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / "state.json"
    written = []
    real_write = orchestrator.state.write_state

    def spy_write(path, obj):
        written.append(obj.railway_workspace)
        real_write(path, obj)

    monkeypatch.setattr(orchestrator.state, "write_state", spy_write)
    orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        with_github=False,
        output_dir=tmp_path / "out",
        state_path=state_path,
        railway_workspace=given,
        raise_on_failure=False,
    )
    assert orchestrator.preflight.run_preflight.call_args.kwargs["railway_workspace"] == expected
    assert mocks["railway"].call_args.kwargs["workspace"] == expected
    assert written and set(written) == {expected}
