"""End-to-end integration tests for the bootstrap orchestrator (U9 / SC1, SC3).

These are the full-pipeline tests. They run entirely offline: every external
provider (preflight, GitHub, Render validation) is stubbed via the
``_patch_all`` monkeypatch harness reused from
:mod:`tests.unit.test_bootstrap_orchestrator`. No real GitHub or Render call is
ever made.

Coverage:

- **SC1** — a clean full run drives every step once and deletes the state file
  at the end. Each provider *create* is called exactly once (no double-creates
  on the happy path).
- **SC3** — Render Blueprint validation is the gate before GitHub: a run with an
  invalid Blueprint creates no repo, fails non-retryable, and keeps the state
  file for inspection.
"""

from __future__ import annotations

from unittest import mock

from agentic_app_bootstrap.bootstrap import orchestrator
from tests.unit.test_bootstrap_orchestrator import _patch_all


# ---------------------------------------------------------------------------
# SC1 — clean full run: every step once, state deleted
# ---------------------------------------------------------------------------


def test_clean_full_run_calls_each_provider_once_and_deletes_state(monkeypatch, tmp_path):
    """SC1: a clean full run drives every step exactly once and deletes the
    state file on success — no manual state edits, no double-creates."""
    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="a full end-to-end app",
        variant="full",
        with_db=True,
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="agent",
    )

    assert result["status"] == "success"

    # Preflight gated the run once, up front.
    mocks["preflight"].assert_called_once()
    # Every step fired exactly once — no double-creates.
    assert mocks["render_template"].call_count == 1
    assert mocks["render_validate"].call_count == 1
    assert mocks["github"].call_count == 1
    assert mocks["github_push"].call_count == 1
    assert mocks["uv_lock"].call_count == 1

    assert result["completed_steps"] == [
        "template", "uv_lock", "render_validate", "github", "git_commit",
    ]
    assert result["deploy_target"] == "render"
    assert result["railway"] is None

    # Success path deletes the state file — no leftover partial state.
    assert not state_path.exists()


def test_clean_render_run_validates_before_github_and_deletes_state(monkeypatch, tmp_path):
    """A clean run validates the Blueprint before it creates the GitHub repo
    and deletes the state file on success."""
    mocks = _patch_all(monkeypatch, tmp_path)
    state_path = tmp_path / ".bootstrap-state.json"
    manager = mock.Mock()
    manager.attach_mock(mocks["render_validate"], "validate")
    manager.attach_mock(mocks["github"], "github")

    result = orchestrator.orchestrate_create_app(
        slug="foo",
        description="a render app",
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="agent",
    )

    assert result["status"] == "success"
    names = [c[0] for c in manager.mock_calls]
    assert names.index("validate") < names.index("github")
    assert result["render"]["status"] == "awaiting_blueprint_apply"
    assert result["auth"]["status"] == "not_configured"
    assert not state_path.exists()


# ---------------------------------------------------------------------------
# SC3 — Blueprint validation gates GitHub; a structural failure keeps state
# ---------------------------------------------------------------------------


def test_end_to_end_invalid_blueprint_leaves_state_and_is_non_retryable(
    monkeypatch, tmp_path
):
    """SC3/R8 boundary: if the rendered Blueprint is structurally invalid, the
    pipeline does NOT declare success — it fails non-retryable, creates no
    GitHub repo, and leaves the state file for inspection."""
    from agentic_app_bootstrap.output_schema import FailureEnvelope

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
    state_path = tmp_path / ".bootstrap-state.json"
    envelope = orchestrator.orchestrate_create_app(
        slug="foo",
        with_frontend=False,  # Backend only: no Expo client to render.
        description="x",
        with_github=True,
        output_dir=tmp_path / "out",
        state_path=state_path,
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    model = FailureEnvelope.model_validate(envelope)
    assert model.status == "failed"
    assert model.checkpoint == "render_validate"
    assert model.retryable is False
    mocks["github"].assert_not_called()
    # State survives — the broken app must be inspectable, not silently cleaned.
    assert state_path.exists()
