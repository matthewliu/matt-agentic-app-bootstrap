"""Resume / idempotency integration tests for the bootstrap orchestrator.

U9 / SC2, SC4, R8. These prove the recovery contract: a mid-pipeline kill
resumes cleanly with no double-creates, a bad-credential run is blocked before
any external resource is created, a *structural* (non-retryable) failure causes
``--resume`` to refuse rather than loop, and a run that started on Railway
(removed) is refused before anything runs.

All external providers are stubbed via the ``_patch_all`` harness reused from
:mod:`tests.unit.test_bootstrap_orchestrator`, so these run fully offline. A
mid-pipeline kill is simulated by making a chosen stubbed step return a
failure envelope, then re-running ``orchestrate_create_app(resume=True, ...)``
against the SAME state file and asserting the recovery contract.
"""

from __future__ import annotations

from datetime import datetime, UTC

import pytest

from agentic_app_bootstrap.bootstrap import orchestrator
from agentic_app_bootstrap.bootstrap import state as state_mod
from agentic_app_bootstrap.bootstrap.state import BootstrapState
from tests.unit.test_bootstrap_orchestrator import _patch_all


# ---------------------------------------------------------------------------
# SC2 / R3 — kill after the GitHub repo exists, resume does not re-create it
# ---------------------------------------------------------------------------


def test_kill_after_github_repo_resume_does_not_recreate(monkeypatch, tmp_path):
    """SC2/R3: a mid-pipeline kill AFTER the GitHub repo was created (the push
    failed) followed by ``--resume`` must NOT create the repo again. It
    validates the Blueprint again (the push is not done) and pushes once."""
    state_path = tmp_path / ".bootstrap-state.json"

    # --- Run 1: repo created, then the push fails (transient). ---
    mocks1 = _patch_all(monkeypatch, tmp_path)
    mocks1["github_push"].return_value = {
        "status": "failed",
        "error_code": "GH_GIT_ERROR",
        "exit_code": 128,
        "error_message": "connection reset",
    }
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=True,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    assert mocks1["github"].call_count == 1
    persisted = state_mod.read_state(state_path)
    assert persisted.checkpoints.get("github") is True
    assert not persisted.checkpoints.get("git_commit")
    assert persisted.last_failure_retryable is True

    # --- Run 2: resume; the push now succeeds. ---
    mocks2 = _patch_all(monkeypatch, tmp_path)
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
    assert mocks2["github"].call_count == 0
    assert mocks2["render_template"].call_count == 0
    assert mocks2["render_validate"].call_count == 1
    assert mocks2["github_push"].call_count == 1
    assert not state_path.exists()


# ---------------------------------------------------------------------------
# SC4 — preflight blocks bad creds before any external resource is created
# ---------------------------------------------------------------------------


def test_preflight_blocks_bad_creds_before_any_create(monkeypatch, tmp_path):
    """SC4: a failing preflight aborts the run before ANY provider create /
    provider call happens, and the envelope is non-retryable (nothing was
    created, so there is nothing to resume)."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    mocks = _patch_all(
        monkeypatch,
        tmp_path,
        preflight_result={
            "status": "failed",
            "checkpoint": "preflight",
            "error_code": "RENDER_AUTH_FAILED",
            "exit_code": 2,
            "error_message": "run `render login` to authenticate",
        },
    )
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        with_db=True,
        output_dir=tmp_path / "out",
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    mocks["preflight"].assert_called_once()
    # NOTHING downstream fired — no provider create of any kind.
    mocks["github"].assert_not_called()
    mocks["github_push"].assert_not_called()
    mocks["render_validate"].assert_not_called()
    mocks["render_template"].assert_not_called()

    model = FailureEnvelope.model_validate(envelope)
    assert model.error_code == "RENDER_AUTH_FAILED"
    assert model.retryable is False


# ---------------------------------------------------------------------------
# R8 — a non-retryable (structural) failure causes --resume to REFUSE
# ---------------------------------------------------------------------------


def test_non_retryable_validation_failure_refuses_resume(monkeypatch, tmp_path):
    """R8: a STRUCTURAL failure (an invalid Blueprint) persists a non-retryable
    marker; on ``--resume`` the orchestrator REFUSES to re-run — it re-executes
    no steps and reports the structural failure — instead of looping."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

    state_path = tmp_path / ".bootstrap-state.json"

    # --- Run 1: the template renders, the Blueprint validation fails. ---
    _patch_all(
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
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=True,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    # The non-retryable marker is persisted so resume can honor it.
    persisted = state_mod.read_state(state_path)
    assert persisted.last_failure_retryable is False
    assert persisted.last_failure_code == "RENDER_BLUEPRINT_INVALID"

    # --- Run 2: resume. Even though validation would now pass, resume must
    # refuse to re-run a structurally-broken app. ---
    mocks2 = _patch_all(monkeypatch, tmp_path)
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        resume=True,
        raise_on_failure=False,
    )
    # It refused: NO steps were re-executed.
    mocks2["render_validate"].assert_not_called()
    mocks2["github"].assert_not_called()
    mocks2["render_template"].assert_not_called()

    # And it reported the structural failure, non-retryable.
    model = FailureEnvelope.model_validate(envelope)
    assert model.status == "failed"
    assert model.checkpoint == "resume"
    assert model.error_code == "RENDER_BLUEPRINT_INVALID"
    assert model.retryable is False


def test_retryable_failure_still_allows_resume(monkeypatch, tmp_path):
    """R8 boundary: a TRANSIENT (retryable) failure must NOT block resume — the
    marker stays truthy and ``--resume`` proceeds to completion. This guards the
    refuse logic against over-triggering on ordinary transient failures."""
    state_path = tmp_path / ".bootstrap-state.json"

    # --- Run 1: the validation call fails transiently (Render 503). ---
    _patch_all(
        monkeypatch,
        tmp_path,
        render_validate_result={
            "status": "failed",
            "error_code": "RENDER_VALIDATE_FAILED",
            "exit_code": 1,
            "error_message": "validation request failed with status 503",
            "retryable": True,
        },
    )
    with pytest.raises(SystemExit):
        orchestrator.orchestrate_create_app(
            slug="foo",
            with_frontend=False,  # Backend only: no Expo client to render.
            description="x",
            with_github=True,
            output_dir=tmp_path / "out",
            state_path=state_path,
            scaffolded_by="manual",
        )
    persisted = state_mod.read_state(state_path)
    # Transient failure → marker is retryable-True, resume is allowed.
    assert persisted.last_failure_retryable is True

    # --- Run 2: resume; validation now passes → run completes. ---
    mocks2 = _patch_all(monkeypatch, tmp_path)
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
    # The template step was done; the failed validation is retried, then the
    # repo is created and pushed.
    mocks2["render_template"].assert_not_called()
    mocks2["render_validate"].assert_called_once()
    mocks2["github"].assert_called_once()
    mocks2["github_push"].assert_called_once()
    assert not state_path.exists()


# ---------------------------------------------------------------------------
# Railway support was removed: an old Railway run cannot resume
# ---------------------------------------------------------------------------


def test_resume_of_a_half_made_railway_run_is_refused(monkeypatch, tmp_path):
    """A Railway run that stopped after creating its project is refused with
    RAILWAY_REMOVED. No provider call runs and the state file keeps the IDs
    the owner needs to delete the Railway resources by hand."""
    state_path = tmp_path / ".bootstrap-state.json"
    state_mod.write_state(
        state_path,
        BootstrapState(
            app_slug="foo",
            variant="full",
            scaffolded_by="manual",
            created_at=datetime.now(tz=UTC),
            checkpoints={"github": True, "railway": True},
            resource_ids={"railway_project_id": "6ba7b810-9dad-11d1-80b4-00c04fd430c8"},
            last_completed_step="railway",
            deploy_target="railway",
            auth_provider="google",
            railway_workspace="agent-sandbox",
            frontend="none",
        ),
    )
    before = state_path.read_text()
    mocks = _patch_all(monkeypatch, tmp_path)

    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        output_dir=tmp_path / "out",
        state_path=state_path,
        resume=True,
        raise_on_failure=False,
    )

    assert envelope["error_code"] == "RAILWAY_REMOVED"
    assert envelope["retryable"] is False
    assert "Delete a Railway app" in envelope["error_message"]
    for name in ("preflight", "github", "github_push", "render_validate", "render_template"):
        mocks[name].assert_not_called()
    assert state_path.read_text() == before
