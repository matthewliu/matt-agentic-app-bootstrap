"""Frontend choice: every frontend is the Expo app; Vite was removed.

Covers the resolution rules (R1, R3, R5), the usage errors that must fire
before any side effect (KTD14), the resume rules, and the development app
IDs (KTD16). `--frontend` stays as a hidden flag: `expo` changes nothing,
and any other value fails. A Logto app must pass `--no-frontend`; Logto
removal is a separate Bootstrap change.
"""

from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from agentic_app_bootstrap import cli
from agentic_app_bootstrap.bootstrap import orchestrator
from agentic_app_bootstrap.bootstrap.state import BootstrapState
from tests.conftest import plain
from tests.unit.test_bootstrap_orchestrator import (
    _RENDER_PREFLIGHT_OK,
    _patch_all,
    _render_run,
)


def _template_data(mocks) -> dict:
    return mocks["render_template"].call_args.kwargs["data"]


def _assert_refused_before_side_effects(result, mocks, error_code="FRONTEND_CONFLICT"):
    assert result["status"] == "failed"
    assert result["error_code"] == error_code
    assert result["exit_code"] == 1
    assert result["retryable"] is False
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def test_google_app_defaults_to_expo(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path)

    assert result["status"] == "success"
    assert result["frontend"] == "expo"
    data = _template_data(mocks)
    assert data["include_frontend"] is True
    assert data["frontend_framework"] == "expo"


def test_explicit_expo_changes_nothing(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, frontend="expo")

    assert result["status"] == "success"
    assert result["frontend"] == "expo"
    assert _template_data(mocks)["frontend_framework"] == "expo"


def test_no_frontend_reports_none(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, with_frontend=False)

    assert result["status"] == "success"
    assert result["frontend"] is None
    assert _template_data(mocks)["include_frontend"] is False


def test_variant_without_a_frontend_reports_none(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, variant="lightweight-api")

    assert result["status"] == "success"
    assert result["frontend"] is None
    assert _template_data(mocks)["include_frontend"] is False


def test_dry_run_reports_the_frontend(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, dry_run=True)

    assert result["dry_run"] is True
    assert result["frontend"] == "expo"
    mocks["render_template"].assert_not_called()


# ---------------------------------------------------------------------------
# Usage errors (before any side effect, dry run included)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("overrides", [
    {"frontend": "vite"},
    {"frontend": "vite", "with_db": False},
    {"frontend": "vite", "auth_provider": "logto"},
    {"frontend": "next"},
])
def test_any_frontend_but_expo_is_refused(monkeypatch, tmp_path, overrides, dry_run):
    """The Vite frontend was removed. The refusal names it and the way out."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, dry_run=dry_run, raise_on_failure=False, **overrides)

    _assert_refused_before_side_effects(result, mocks)
    assert "the Vite frontend was removed" in result["error_message"]
    assert "--no-frontend" in result["error_message"]
    assert not (tmp_path / ".bootstrap-state.json").exists()


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("frontend", [None, "expo"])
def test_logto_app_with_a_frontend_is_refused(monkeypatch, tmp_path, frontend, dry_run):
    """The frontend needs Google sign-in. A Logto app must say --no-frontend."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(
        tmp_path, auth_provider="logto", frontend=frontend, dry_run=dry_run,
        raise_on_failure=False,
    )

    _assert_refused_before_side_effects(result, mocks)
    assert "needs Google sign-in" in result["error_message"]
    assert "--no-frontend" in result["error_message"]


def test_logto_app_without_a_frontend_is_allowed(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(tmp_path, auth_provider="logto", with_frontend=False)

    assert result["status"] == "success"
    assert result["frontend"] is None
    assert _template_data(mocks)["include_frontend"] is False


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("frontend", ["expo", "vite"])
def test_frontend_with_no_frontend_is_refused(monkeypatch, tmp_path, frontend, dry_run):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(
        tmp_path, frontend=frontend, with_frontend=False, dry_run=dry_run,
        raise_on_failure=False,
    )

    _assert_refused_before_side_effects(result, mocks)
    assert "--no-frontend" in result["error_message"]


def test_frontend_on_a_variant_without_a_frontend_is_refused(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(
        tmp_path, variant="lightweight-api", frontend="expo", raise_on_failure=False,
    )

    _assert_refused_before_side_effects(result, mocks)
    assert "--variant full" in result["error_message"]


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("frontend", [None, "expo"])
def test_expo_without_a_database_is_refused(monkeypatch, tmp_path, frontend, dry_run):
    """Q2: the resolved choice is checked, so the default Expo app with
    --no-db fails too, and the message names the way out."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    result = _render_run(
        tmp_path, frontend=frontend, with_db=False, dry_run=dry_run, raise_on_failure=False,
    )

    _assert_refused_before_side_effects(result, mocks)
    assert "Remove --no-db, or add --no-frontend" in result["error_message"]
    assert not (tmp_path / ".bootstrap-state.json").exists()


def test_usage_error_raises_with_the_envelope(monkeypatch, tmp_path):
    _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    with pytest.raises(SystemExit) as exc:
        _render_run(tmp_path, with_db=False)

    assert exc.value.code == 1
    assert exc.value.envelope["error_code"] == "FRONTEND_CONFLICT"


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------


def _write_state(tmp_path, **fields) -> str:
    state_path = tmp_path / ".bootstrap-state.json"
    body = json.dumps({
        "app_slug": "foo",
        "variant": "full",
        "scaffolded_by": "manual",
        "created_at": "2026-12-01T00:00:00Z",
        "checkpoints": {"preflight": True},
        "last_completed_step": "preflight",
        "deploy_target": "render",
        "auth_provider": "google",
        **fields,
    })
    state_path.write_text(body)
    return body


def test_legacy_state_without_a_frontend_resolves_to_vite():
    state = BootstrapState.model_validate({
        "app_slug": "foo",
        "variant": "full",
        "scaffolded_by": "manual",
        "created_at": "2026-12-01T00:00:00Z",
    })

    assert state.frontend is None
    assert state.resolved_frontend == "vite"


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("recorded", [None, "vite"], ids=["legacy", "vite"])
def test_resume_of_a_vite_run_is_refused(monkeypatch, tmp_path, recorded, dry_run):
    """A run that rendered Vite cannot resume. The state file stays as it was."""
    fields = {} if recorded is None else {"frontend": recorded}
    before = _write_state(tmp_path, **fields)
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(tmp_path, resume=True, dry_run=dry_run, raise_on_failure=False)

    _assert_refused_before_side_effects(result, mocks, error_code="FRONTEND_MISMATCH")
    if recorded is None:
        # An older state file cannot tell Vite from no frontend; say how to
        # resume a backend-only run.
        assert "treated as a Vite run" in result["error_message"]
        assert "resume with --no-frontend" in result["error_message"]
    else:
        assert "started with the Vite frontend" in result["error_message"]
    assert "create a new app" in result["error_message"].lower()
    assert (tmp_path / ".bootstrap-state.json").read_text() == before


def test_resume_uses_the_recorded_expo_choice(monkeypatch, tmp_path):
    _write_state(tmp_path, frontend="expo")
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(tmp_path, resume=True)

    assert result["frontend"] == "expo"
    assert _template_data(mocks)["frontend_framework"] == "expo"


def test_resumed_expo_run_without_a_database_is_refused(monkeypatch, tmp_path):
    before = _write_state(tmp_path, frontend="expo")
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(tmp_path, resume=True, with_db=False, raise_on_failure=False)

    _assert_refused_before_side_effects(result, mocks)
    assert (tmp_path / ".bootstrap-state.json").read_text() == before


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize(
    ("recorded", "overrides", "started_with"),
    [
        # A run without a frontend cannot gain one on resume.
        ("none", {"frontend": "vite"}, "--no-frontend"),
        ("none", {"frontend": "expo"}, "--no-frontend"),
        # A run with a frontend cannot drop it on resume.
        ("expo", {"with_frontend": False}, "a frontend (the Expo app)"),
        # A Vite run (recorded, or legacy before the option) cannot become Expo.
        ("vite", {"frontend": "expo"}, "the Vite frontend"),
        (None, {"frontend": "expo"}, "treated as a Vite run"),
    ],
)
def test_resume_refuses_a_different_frontend_choice(
    monkeypatch, tmp_path, recorded, overrides, started_with, dry_run
):
    fields = {} if recorded is None else {"frontend": recorded}
    before = _write_state(tmp_path, **fields)
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, resume=True, dry_run=dry_run, raise_on_failure=False, **overrides,
    )

    _assert_refused_before_side_effects(result, mocks, error_code="FRONTEND_MISMATCH")
    assert started_with in result["error_message"]
    assert (tmp_path / ".bootstrap-state.json").read_text() == before


@pytest.mark.parametrize(
    "overrides",
    [{"with_frontend": False}, {}],
    ids=["no-frontend-again", "plain-resume"],
)
def test_resume_of_a_run_without_a_frontend_keeps_none(monkeypatch, tmp_path, overrides):
    """R5: --resume uses the recorded choice, with or without --no-frontend."""
    _write_state(tmp_path, frontend="none")
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(tmp_path, resume=True, **overrides)

    assert result["status"] == "success"
    assert result["frontend"] is None
    assert _template_data(mocks)["include_frontend"] is False


def test_legacy_resume_with_no_frontend_is_allowed(monkeypatch, tmp_path):
    """Older state files cannot tell; --no-frontend given again is kept."""
    _write_state(tmp_path)
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(tmp_path, resume=True, with_frontend=False)

    assert result["status"] == "success"
    assert _template_data(mocks)["include_frontend"] is False


@pytest.mark.parametrize("dry_run", [False, True])
def test_legacy_resume_with_no_frontend_is_refused_over_a_vite_tree(
    monkeypatch, tmp_path, dry_run,
):
    """An older state file cannot tell Vite from no frontend, but the app
    folder can: a rendered frontend/ means the run was a Vite run."""
    before = _write_state(tmp_path)
    (tmp_path / "frontend").mkdir()
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    result = _render_run(
        tmp_path, resume=True, with_frontend=False, dry_run=dry_run, raise_on_failure=False,
    )

    _assert_refused_before_side_effects(result, mocks, error_code="FRONTEND_MISMATCH")
    assert "treated as a Vite run" in result["error_message"]
    assert (tmp_path / ".bootstrap-state.json").read_text() == before


def test_legacy_state_keeps_its_missing_value_when_rewritten(monkeypatch, tmp_path):
    """A resumed legacy run (with --no-frontend again) rewrites the state
    file; the field stays absent (null), so a later resume still reads it as
    a legacy run."""
    _write_state(tmp_path)
    _patch_all(
        monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK, raise_in="github",
    )

    result = _render_run(
        tmp_path, resume=True, with_frontend=False, raise_on_failure=False,
    )

    assert result["status"] == "failed"
    assert json.loads((tmp_path / ".bootstrap-state.json").read_text())["frontend"] is None


def test_new_state_records_no_frontend_as_none(monkeypatch, tmp_path):
    _patch_all(
        monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK, raise_in="github",
    )
    _render_run(tmp_path, with_frontend=False, raise_on_failure=False)

    recorded = json.loads((tmp_path / ".bootstrap-state.json").read_text())
    assert recorded["frontend"] == "none"


def test_new_state_records_the_frontend(monkeypatch, tmp_path):
    """The state file written during a run holds the choice, so a resume
    after a later failure keeps it."""
    _patch_all(
        monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK,
        raise_in="github",
    )
    result = _render_run(tmp_path, raise_on_failure=False)

    assert result["status"] == "failed"

    recorded = json.loads((tmp_path / ".bootstrap-state.json").read_text())
    assert recorded["frontend"] == "expo"


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------


@pytest.fixture
def seen(monkeypatch):
    seen: dict[str, object] = {}

    def _spy(slug, **kwargs):
        seen.update(kwargs)
        return {
            "schema_version": 1,
            "status": "success",
            "app_slug": slug,
            "variant": kwargs.get("variant", "full"),
            "scaffolded_by": "manual",
            "logto": None,
            "github": None,
            "railway": None,
            "completed_steps": [],
        }

    monkeypatch.setattr(cli, "_load_env_files", lambda: None)
    monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
    return seen


def test_cli_passes_no_frontend_choice_by_default(seen):
    result = CliRunner().invoke(cli.app, ["create-app", "foo"])

    assert result.exit_code == 0, result.stderr
    assert seen["frontend"] is None


@pytest.mark.parametrize("value", ["expo", "EXPO", "vite", "VITE"])
def test_cli_passes_the_frontend_flag(seen, value):
    """Older scripts and the recipe runner pass --frontend. The orchestrator
    decides; the CLI only lowercases it."""
    result = CliRunner().invoke(cli.app, ["create-app", "foo", "--frontend", value])

    assert result.exit_code == 0, result.stderr
    assert seen["frontend"] == value.lower()


def test_cli_hides_the_frontend_flag():
    result = CliRunner().invoke(cli.app, ["create-app", "--help"])

    assert result.exit_code == 0
    # CI's help output has ANSI styling; plain() removes it.
    lines = plain(result.stdout).split()
    assert "--frontend" not in lines
    assert "--no-frontend" in lines


@pytest.mark.parametrize("args", [
    ["--frontend", "vite"],
    ["--frontend", "next"],
    ["--no-frontend", "--frontend", "vite"],
    ["--auth-provider", "logto"],
])
def test_cli_reports_the_conflict_as_json(monkeypatch, tmp_path, args):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    monkeypatch.setattr(cli, "_load_env_files", lambda: None)

    result = CliRunner().invoke(cli.app, [
        "--json", "create-app", "foo", *args, "--output-dir", str(tmp_path / "out"),
    ])

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)
    assert envelope["error_code"] == "FRONTEND_CONFLICT"
    assert envelope["retryable"] is False
    mocks["render_template"].assert_not_called()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("args", [
    ["--frontend", "vite"],
    ["--auth-provider", "logto"],
    ["--no-db"],
])
def test_standalone_preflight_refuses_the_same_frontend_choices(monkeypatch, tmp_path, args):
    """--preflight must not pass a command that the real run refuses, and it
    reports the frontend error before any credential check."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    monkeypatch.setattr(cli, "_load_env_files", lambda: None)

    result = CliRunner().invoke(cli.app, [
        "--json", "create-app", "foo", "--preflight", *args,
        "--output-dir", str(tmp_path / "out"),
    ])

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)
    assert envelope["error_code"] == "FRONTEND_CONFLICT"
    assert envelope["checkpoint"] == "preflight"
    mocks["preflight"].assert_not_called()


def test_standalone_preflight_passes_a_backend_only_logto_app(monkeypatch, tmp_path):
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)
    monkeypatch.setattr(cli, "_load_env_files", lambda: None)

    result = CliRunner().invoke(cli.app, [
        "--json", "create-app", "foo", "--preflight", "--auth-provider", "logto",
        "--no-frontend", "--output-dir", str(tmp_path / "out"),
    ])

    assert result.exit_code == 0, result.stdout
    mocks["preflight"].assert_called_once()


# ---------------------------------------------------------------------------
# Development app IDs (KTD16)
# ---------------------------------------------------------------------------

IOS_BUNDLE_ID = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
ANDROID_PACKAGE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$")
# The backend's accepted mobile redirect scheme (Expo Shell REDIRECT_PATTERN).
REDIRECT_SCHEME = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*){2,}$")
JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
    "const", "continue", "default", "do", "double", "else", "enum", "extends", "false",
    "final", "finally", "float", "for", "goto", "if", "implements", "import",
    "instanceof", "int", "interface", "long", "native", "new", "null", "package",
    "private", "protected", "public", "return", "short", "static", "strictfp", "super",
    "switch", "synchronized", "this", "throw", "throws", "transient", "true", "try",
    "void", "volatile", "while", "_",
}
APP_NAMES = [
    "myapp", "my-app", "m-yapp", "myapp-", "my--app", "a", "a1", "app2go",
    "x-1", "habit-tracker", "new", "class", "int", "do-", "if-else",
]


@pytest.mark.parametrize("dry_run", [False, True])
def test_digit_leading_slug_is_refused_before_side_effects(monkeypatch, tmp_path, dry_run):
    """The template validator requires a letter first, so create-app refuses earlier."""
    mocks = _patch_all(monkeypatch, tmp_path, preflight_result=_RENDER_PREFLIGHT_OK)

    with pytest.raises(SystemExit) as exc_info:
        _render_run(tmp_path, slug="123-notes", dry_run=dry_run)

    envelope = exc_info.value.envelope
    assert envelope["error_code"] == "INVALID_SLUG"
    assert "start with a letter" in envelope["error_message"]
    mocks["preflight"].assert_not_called()
    mocks["render_template"].assert_not_called()
    assert not (tmp_path / ".bootstrap-state.json").exists()


def _app_ids(app_name: str) -> tuple[str, str]:
    """Render the two Copier defaults exactly as copier.yml declares them."""
    import jinja2
    import yaml

    from tests.conftest import TEMPLATE_DIR

    questions = yaml.safe_load((TEMPLATE_DIR / "copier.yml").read_text())
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)

    def render(key: str) -> str:
        return env.from_string(questions[key]["default"]).render(app_name=app_name)

    return render("mobile_app_id"), render("android_package")


@pytest.mark.parametrize("app_name", APP_NAMES)
def test_app_ids_are_legal_on_both_platforms(app_name):
    assert re.fullmatch(r"[a-z][a-z0-9-]*", app_name)  # the create-app slug rule
    ios_id, android_id = _app_ids(app_name)

    assert IOS_BUNDLE_ID.match(ios_id), ios_id
    assert REDIRECT_SCHEME.match(ios_id), ios_id
    assert ANDROID_PACKAGE.match(android_id), android_id
    assert not set(android_id.split(".")) & JAVA_KEYWORDS, android_id


def test_app_ids_are_distinct_for_every_name():
    """my-app and myapp (and every other pair) never share an ID or a
    sign-in callback scheme."""
    ios_ids = {_app_ids(name)[0] for name in APP_NAMES}
    android_ids = {_app_ids(name)[1] for name in APP_NAMES}

    assert len(ios_ids) == len(APP_NAMES)
    assert len(android_ids) == len(APP_NAMES)
    assert _app_ids("my-app") != _app_ids("myapp")
