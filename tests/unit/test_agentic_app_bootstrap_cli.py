"""Unit tests for ``agentic-core`` Typer CLI surface (task #2 + #9).

Covers the root callback (``--version``, ``--json``, ``--debug``) AND the
``create-app`` subcommand wiring (R11 canonical flags, R12 schema
versioning, R4 exit-code contract).

Tests run via Typer's CliRunner so we can assert stdout / stderr split
without spawning subprocesses. The ``create-app`` orchestrator itself is
stubbed — its own end-to-end coverage lives in
``test_bootstrap_orchestrator.py``.
"""

from __future__ import annotations

import json
import os

import pytest
from typer.testing import CliRunner

from agentic_app_bootstrap import __version__, cli
from agentic_app_bootstrap.bootstrap import orchestrator, preflight
from tests.conftest import plain


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


# ---------------------------------------------------------------------------
# Root callback: --version, --help, --json, --debug
# ---------------------------------------------------------------------------


class TestRootCallback:

    def test_version_flag_prints_version_and_exits(self, runner):
        result = runner.invoke(cli.app, ["--version"])
        assert result.exit_code == 0
        assert __version__ in result.stdout

    def test_help_shows_create_app(self, runner):
        result = runner.invoke(cli.app, ["--help"])
        assert result.exit_code == 0
        assert "create-app" in result.stdout

    def test_help_has_no_admin_or_teardown(self, runner):
        """A11: admin and teardown were removed with Logto sign-in."""
        result = runner.invoke(cli.app, ["--help"])
        assert result.exit_code == 0
        out = plain(result.stdout)
        assert "admin" not in out
        assert "teardown" not in out
        for command in ("admin", "teardown"):
            result = runner.invoke(cli.app, [command, "--help"])
            assert result.exit_code == 2

    def test_json_flag_propagates_to_subcommand_ctx(self, runner, monkeypatch):
        """--json on root → ctx.obj['json'] is True in subcommand callback."""

        def _spy(slug, **kwargs):
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": kwargs.get("variant", "full"),
                "scaffolded_by": kwargs.get("scaffolded_by", "manual"),
                "github": None,
                "railway": None,
                "completed_steps": [],
                "dry_run": True,
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--dry-run"]
        )
        assert result.exit_code == 0
        # JSON line on stdout proves the json branch was taken.
        assert json.loads(result.stdout.strip())["status"] == "success"


# ---------------------------------------------------------------------------
# create-app: R11 flags + R4 exit codes + R12 schema versioning
# ---------------------------------------------------------------------------


class TestCreateAppFlags:

    def test_human_mode_prints_orchestrator_progress(self, runner, monkeypatch):
        """The default CLI must surface progress before its final summary."""

        def _spy(slug, **kwargs):
            progress = kwargs["progress"]
            progress("[green]✓[/green] GitHub repository ready")
            progress("[cyan]→[/cyan] Waiting for Railway to build and deploy...")
            progress("    Railway deployment status: [bold]BUILDING[/bold]")
            progress("    Railway deployment status: [bold]SUCCESS[/bold]")
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": "full",
                "scaffolded_by": "manual",
                "github": None,
                "railway": None,
                "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)

        result = runner.invoke(cli.app, ["create-app", "foo", "--no-railway"])

        assert result.exit_code == 0
        assert "GitHub repository ready" in result.stderr
        assert "Waiting for Railway to build and deploy" in result.stderr
        progress = plain(result.stderr)
        assert "Railway deployment status: BUILDING" in progress
        assert "Railway deployment status: SUCCESS" in progress
        assert progress.index("GitHub repository ready") < progress.index(
            "Scaffolded foo"
        )

    def test_json_mode_suppresses_human_progress_callback(self, runner, monkeypatch):
        """Machine-readable mode remains exactly one JSON document on stdout."""
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": "full",
                "scaffolded_by": "manual",
                "github": None,
                "railway": None,
                "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)

        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--no-railway"]
        )

        assert result.exit_code == 0
        assert seen["progress"] is None
        assert json.loads(result.stdout)["status"] == "success"

    def test_legacy_no_mobile_flag_still_works(self, runner, monkeypatch):
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": "full",
                "scaffolded_by": "manual",
                "github": None,
                "railway": None,
                "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--no-mobile", "--no-railway"]
        )

        assert result.exit_code == 0
        assert "with_mobile" not in seen
        assert callable(seen["progress"])

    def test_manual_run_has_no_built_in_workspace(
        self, runner, monkeypatch
    ):
        """With no flag and no RAILWAY_WORKSPACE, no workspace name is
        invented: the CLI must not point other people at the maintainer's."""
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": kwargs.get("variant", "full"),
                "scaffolded_by": kwargs.get("scaffolded_by", "manual"),
                "github": None,
                "railway": None,
                "completed_steps": [],
                "dry_run": True,
            }

        monkeypatch.delenv("RAILWAY_WORKSPACE", raising=False)
        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)

        result = runner.invoke(cli.app, ["create-app", "foo", "--dry-run"])

        assert result.exit_code == 0
        assert seen["railway_workspace"] is None

    def test_railway_workspace_comes_only_from_the_flag(
        self, runner, monkeypatch, tmp_path
    ):
        """An exported RAILWAY_WORKSPACE and a ./.env RAILWAY_WORKSPACE are
        both ignored, even when Railway is selected. Only the flag sets it."""
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": kwargs.get("variant", "full"),
                "scaffolded_by": kwargs.get("scaffolded_by", "manual"),
                "github": None,
                "railway": None,
                "completed_steps": [],
                "dry_run": True,
            }

        (tmp_path / ".env").write_text("RAILWAY_WORKSPACE=from-dotenv\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("RAILWAY_WORKSPACE", "from-shell")
        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)

        result = runner.invoke(
            cli.app,
            ["create-app", "foo", "--dry-run", "--deploy-target", "railway"],
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "railway"
        assert seen["railway_workspace"] is None

        result = runner.invoke(
            cli.app,
            ["create-app", "foo", "--dry-run", "--railway-workspace", "from-flag"],
        )
        assert result.exit_code == 0, result.stderr
        assert seen["railway_workspace"] == "from-flag"

    def test_help_lists_canonical_r11_flags(self, runner):
        """Help lists the active flags and hides the retired mobile flag."""
        result = runner.invoke(cli.app, ["create-app", "--help"])
        assert result.exit_code == 0
        for flag in (
            "--no-db",
            "--no-frontend",
            "--no-railway",
            "--no-github",
            "--variant",
            "--dry-run",
            "--api-version",
        ):
            assert flag in plain(result.stdout), (
                f"{flag} missing from --help output"
            )
        assert "--no-mobile" not in plain(result.stdout)

    def test_help_hides_removed_flags(self, runner):
        """A11: removed flags stay hidden for one release (D4)."""
        result = runner.invoke(cli.app, ["create-app", "--help"])
        assert result.exit_code == 0
        out = plain(result.stdout)
        for flag in (
            "--auth-provider", "--admin-keystore", "--passphrase-fd",
            "--platform-domain", "--no-logto", "--no-auth", "--with-auth", "--with-db",
        ):
            assert flag not in out, flag

    @pytest.mark.parametrize(
        "flag",
        [
            ["--admin-keystore", "/tmp/ks.json"],
            ["--passphrase-fd", "3"],
            ["--platform-domain", "example.com"],
            ["--no-logto"],
            ["--no-auth"],
            ["--with-auth"],
        ],
        ids=lambda f: f[0],
    )
    def test_removed_flag_exits_one_with_a_json_error(self, runner, monkeypatch, flag):
        """A9 / D4: each removed flag gives a JSON error that names the flag and
        the final Logto tag. Nothing runs."""
        called = []
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app", lambda *a, **k: called.append(1)
        )
        monkeypatch.setattr(preflight, "run_preflight", lambda **k: called.append(1))
        result = runner.invoke(cli.app, ["--json", "create-app", "foo", *flag])
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "REMOVED_FLAG"
        assert payload["error_message"].startswith(f"{flag[0]} was removed:")
        assert orchestrator.FINAL_LOGTO_TAG in payload["error_message"]
        assert payload["retryable"] is False
        assert payload["schema_version"] == 2
        assert called == []

    def test_removed_flag_is_checked_before_the_preflight_run(self, runner, monkeypatch):
        called = []
        monkeypatch.setattr(preflight, "run_preflight", lambda **k: called.append(1))
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--preflight", "--no-auth"]
        )
        assert result.exit_code == 1
        assert json.loads(result.stdout)["error_code"] == "REMOVED_FLAG"
        assert called == []

    def test_auth_provider_logto_exits_logto_removed(self, runner, monkeypatch):
        called = []
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app", lambda *a, **k: called.append(1)
        )
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--auth-provider", "logto", "--dry-run"],
        )
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "LOGTO_REMOVED"
        assert orchestrator.FINAL_LOGTO_TAG in payload["error_message"]
        assert payload["retryable"] is False
        assert called == []

    def test_auth_provider_google_is_a_no_op(self, runner, monkeypatch):
        """A4: the hidden --auth-provider google changes nothing the
        orchestrator receives."""
        calls = []
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app",
            lambda *a, **k: calls.append(k) or {
                "schema_version": 2, "status": "success", "app_slug": "foo",
                "variant": "full", "scaffolded_by": "manual",
            },
        )
        plain_run = runner.invoke(cli.app, ["--json", "create-app", "foo"])
        with_flag = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--auth-provider", "google"]
        )
        assert plain_run.exit_code == 0, plain_run.stdout
        assert with_flag.exit_code == 0, with_flag.stdout
        assert len(calls) == 2
        assert calls[0] == calls[1]

    def test_auth_provider_google_is_still_accepted(self, runner):
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--auth-provider", "google", "--dry-run"],
        )
        assert result.exit_code == 0, result.stdout
        assert json.loads(result.stdout)["auth"]["provider"] == "google_oidc"

    def test_static_dashboard_variant_exits_variant_removed(self, runner):
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--variant", "static-dashboard", "--dry-run"],
        )
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "VARIANT_REMOVED"
        assert "--variant full" in payload["error_message"]
        assert payload["retryable"] is False

    def test_with_db_is_accepted_and_has_no_effect(self, runner, monkeypatch):
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2, "status": "success", "app_slug": slug,
                "variant": "full", "scaffolded_by": "manual", "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        result = runner.invoke(cli.app, ["create-app", "foo", "--with-db"])
        assert result.exit_code == 0, result.stdout
        assert seen["with_db"] is True
        result = runner.invoke(cli.app, ["create-app", "foo", "--with-db", "--no-db"])
        assert result.exit_code == 1

    def test_unsupported_api_version_exits_one(self, runner):
        """R12/D7: only --api-version 2 exists. Version 1 had the logto blocks."""
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--api-version", "1", "--dry-run"],
        )
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "UNSUPPORTED_API_VERSION"
        assert "logto" in payload["error_message"]

    def test_api_version_2_accepted(self, runner):
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--api-version", "2", "--dry-run"],
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout)["schema_version"] == 2

    def test_dry_run_succeeds_human_mode(self, runner):
        """Pretty (non-JSON) mode still works for the interactive path."""
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--dry-run"]
        )
        assert result.exit_code == 0


class TestCreateAppExitCodes:

    def test_invalid_slug_exits_one(self, runner):
        result = runner.invoke(
            cli.app, ["--json", "create-app", "BAD-Slug", "--dry-run"]
        )
        assert result.exit_code == 1

    def test_deterministic_flag_failure_is_not_retryable(self, runner):
        """Fix 10: a deterministic flag-validation failure (unsupported
        --api-version) must emit retryable=false — re-running with the same
        flags can never succeed."""
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--api-version", "3", "--dry-run"],
        )
        assert result.exit_code == 1
        payload = json.loads(result.stdout.strip())
        assert payload["error_code"] == "UNSUPPORTED_API_VERSION"
        assert payload["retryable"] is False

    def test_unhandled_exception_exits_three(self, runner, monkeypatch):
        """R4: provisioning-class failure → exit 3, no traceback on stdout."""

        def _boom(*args, **kwargs):
            raise RuntimeError("simulated unhandled failure")

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _boom)
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--dry-run"]
        )
        assert result.exit_code == 3
        assert "Traceback" not in result.stdout


class TestCreateAppPreflightFlag:
    """--preflight runs only credential validation and creates nothing (§R6)."""

    def test_preflight_pass_exits_zero_without_orchestrating(self, runner, monkeypatch):
        called = {"orchestrate": 0}

        def _spy(*args, **kwargs):
            called["orchestrate"] += 1
            return {}

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        monkeypatch.setattr(
            preflight, "run_preflight", lambda **k: {"status": "success", "checkpoint": "preflight"}
        )
        result = runner.invoke(cli.app, ["create-app", "foo", "--preflight"])
        assert result.exit_code == 0
        assert called["orchestrate"] == 0

    @pytest.mark.parametrize(
        ("pf_result", "exit_code", "status"),
        [
            ({"status": "success", "checkpoint": "preflight"}, 0, "success"),
            ({"status": "failed", "checkpoint": "preflight",
              "error_code": "PREFLIGHT_RAILWAY_MISSING", "exit_code": 5,
              "error_message": "`railway` binary not found on PATH."}, 5, "failed"),
        ],
        ids=["success", "failure"],
    )
    def test_preflight_json_envelope_is_schema_v2(
        self, runner, monkeypatch, pf_result, exit_code, status
    ):
        """A4: the real --preflight envelopes (not a mocked orchestrator
        envelope) carry schema_version 2."""
        monkeypatch.setattr(preflight, "run_preflight", lambda **k: pf_result)
        result = runner.invoke(cli.app, ["--json", "create-app", "foo", "--preflight"])
        assert result.exit_code == exit_code, result.stdout
        payload = json.loads(result.stdout)
        assert payload["schema_version"] == 2
        assert payload["status"] == status
        assert "logto" not in json.dumps(payload).lower()

    def test_preflight_failure_surfaces_error_code_and_exit(self, runner, monkeypatch):
        monkeypatch.setattr(
            preflight,
            "run_preflight",
            lambda **k: {
                "status": "failed",
                "checkpoint": "preflight",
                "error_code": "PREFLIGHT_RAILWAY_MISSING",
                "exit_code": 5,
                "error_message": "`railway` binary not found on PATH.",
            },
        )
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--preflight"]
        )
        assert result.exit_code == 5
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "PREFLIGHT_RAILWAY_MISSING"

    def test_preflight_failure_is_not_retryable(self, runner, monkeypatch):
        """Fix 10: the standalone --preflight failure must mirror the
        orchestrator's retryable=False for the same deterministic (CLI login)
        failure class — NOT default to retryable=true."""
        monkeypatch.setattr(
            preflight,
            "run_preflight",
            lambda **k: {
                "status": "failed",
                "checkpoint": "preflight",
                "error_code": "PREFLIGHT_RAILWAY_MISSING",
                "exit_code": 5,
                "error_message": "`railway` binary not found on PATH.",
            },
        )
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--preflight"]
        )
        payload = json.loads(result.stdout)
        assert payload["retryable"] is False

    def test_preflight_forwards_provider_optouts(self, runner, monkeypatch):
        captured = {}

        def _capture(**kwargs):
            captured.update(kwargs)
            return {"status": "success", "checkpoint": "preflight"}

        monkeypatch.setattr(preflight, "run_preflight", _capture)
        result = runner.invoke(
            cli.app,
            # The legacy Railway flags select the Railway target.
            ["create-app", "foo", "--preflight", "--no-railway", "--no-github", "--no-frontend"],
        )
        assert result.exit_code == 0
        assert captured.get("with_railway") is False
        assert captured.get("with_github") is False


class TestDeployTargetResolution:
    """KTD11: target resolution for create-app and --preflight."""

    @pytest.fixture
    def seen(self, monkeypatch):
        seen: dict[str, object] = {}

        def _spy(slug, **kwargs):
            seen.update(kwargs)
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": kwargs.get("variant", "full"),
                "scaffolded_by": "manual",
                "github": None,
                "railway": None,
                "completed_steps": [],
            }

        monkeypatch.delenv("RAILWAY_WORKSPACE", raising=False)
        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        return seen

    def test_no_deploy_flags_resolve_to_render(self, runner, seen):
        result = runner.invoke(cli.app, ["create-app", "foo"])
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"
        assert seen["with_deploy"] is True
        assert "auth_provider" not in seen

    def test_no_railway_alone_resolves_to_railway(self, runner, seen):
        result = runner.invoke(cli.app, ["create-app", "foo", "--no-railway"])
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "railway"
        assert seen["with_railway"] is False

    def test_railway_workspace_flag_resolves_to_railway(self, runner, seen):
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--railway-workspace", "x"]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "railway"
        assert seen["railway_workspace"] == "x"
        # --railway-workspace alone used to select Logto; now no sign-in
        # choice reaches the orchestrator at all.
        assert not {"auth_provider", "with_logto", "with_auth"} & set(seen)

    def test_explicit_railway_target(self, runner, seen):
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--deploy-target", "railway"]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "railway"

    def test_exported_railway_workspace_does_not_select_railway(
        self, runner, seen, monkeypatch
    ):
        monkeypatch.setenv("RAILWAY_WORKSPACE", "agent-sandbox")
        result = runner.invoke(cli.app, ["create-app", "foo"])
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"

    def test_exported_railway_workspace_does_not_block_render(
        self, runner, seen, monkeypatch
    ):
        monkeypatch.setenv("RAILWAY_WORKSPACE", "agent-sandbox")
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--deploy-target", "render"]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"

    def test_dotenv_railway_workspace_does_not_select_railway(
        self, runner, seen, monkeypatch, tmp_path
    ):
        (tmp_path / ".env").write_text("RAILWAY_WORKSPACE=from-dotenv\n")
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(cli.app, ["create-app", "foo"])
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"
        assert "RAILWAY_WORKSPACE" not in os.environ

    @pytest.mark.parametrize(
        "extra",
        [
            ["--no-railway"],
            ["--railway-workspace", "x"],
        ],
    )
    def test_render_target_conflicts_are_usage_errors(self, runner, seen, extra):
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--deploy-target", "render", *extra],
        )
        # Exit 1 is the R4 bad-flag user error; exit 2 means a login failed.
        assert result.exit_code == 1
        assert seen == {}
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "DEPLOY_TARGET_CONFLICT"
        assert payload["exit_code"] == 1
        assert payload["retryable"] is False

    def test_invalid_target_value_is_usage_error(self, runner, seen):
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--deploy-target", "heroku"]
        )
        assert result.exit_code == 2
        assert seen == {}

    def test_no_deploy_keeps_render_and_disables_deploy(self, runner, seen):
        result = runner.invoke(cli.app, ["create-app", "foo", "--no-deploy"])
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"
        assert seen["with_deploy"] is False

    def test_output_dir_reaches_orchestrator(self, runner, seen, tmp_path):
        target = tmp_path / "x"
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--output-dir", str(target)]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["output_dir"] == target

    def test_output_dir_defaults_to_none(self, runner, seen):
        result = runner.invoke(cli.app, ["create-app", "foo"])
        assert result.exit_code == 0, result.stderr
        assert seen["output_dir"] is None

    @staticmethod
    def _write_state(app_root, deploy_target, auth_provider="google", variant="full"):
        app_dir = app_root / "foo"
        app_dir.mkdir(parents=True)
        payload = {
            "schema_version": 1,
            "app_slug": "foo",
            "variant": variant,
            "scaffolded_by": "manual",
            "created_at": "2026-11-01T00:00:00Z",
            "checkpoints": {"template": True},
            "resource_ids": {},
            "last_completed_step": "template",
            # A state with no recorded frontend is a Vite run, which cannot resume.
            "frontend": "none",
        }
        if deploy_target is not None:
            payload["deploy_target"] = deploy_target
        if auth_provider is not None:
            payload["auth_provider"] = auth_provider
        (app_dir / ".bootstrap-state.json").write_text(json.dumps(payload))

    def test_bare_resume_of_legacy_railway_state_resolves_to_railway(
        self, runner, seen, tmp_path
    ):
        # A state file with no deploy_target field loads as railway. It records
        # auth_provider google so the Logto refusal does not apply; a real file
        # that old has no auth_provider either, and
        # test_logto_resume_is_refused_before_any_mode_and_keeps_state covers it.
        self._write_state(tmp_path, None)
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--resume", "--output-dir", str(tmp_path)]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "railway"

    def test_resume_of_a_logto_run_reports_logto_removed(
        self, runner, monkeypatch, tmp_path
    ):
        """The real orchestrator refuses a state file from a Logto run before
        preflight, with a JSON error that names the final Logto tag."""
        called = []
        monkeypatch.setattr(preflight, "run_preflight", lambda **_: called.append(1))
        self._write_state(tmp_path, "railway", auth_provider="logto")
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--resume", "--output-dir", str(tmp_path)],
        )
        assert result.exit_code == 1, result.stdout
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "LOGTO_REMOVED"
        assert payload["retryable"] is False
        assert called == []

    @pytest.mark.parametrize("mode", [[], ["--dry-run"], ["--preflight"]],
                             ids=["run", "dry-run", "preflight"])
    @pytest.mark.parametrize(
        ("deploy_target", "auth_provider"),
        [("railway", "logto"), ("railway", None), ("render", "logto")],
        ids=["recorded-logto", "inferred-old-railway", "render-logto"],
    )
    def test_logto_resume_is_refused_before_any_mode_and_keeps_state(
        self, runner, monkeypatch, tmp_path, mode, deploy_target, auth_provider
    ):
        """A1: an explicit or inferred Logto run is refused before --dry-run,
        --preflight, or a real run. Nothing runs and the state file stays."""
        called = []
        monkeypatch.setattr(preflight, "run_preflight", lambda **_: called.append("pf"))
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app", lambda *a, **k: called.append("run")
        )
        self._write_state(tmp_path, deploy_target, auth_provider=auth_provider)
        state_path = tmp_path / "foo" / ".bootstrap-state.json"
        before = state_path.read_bytes()
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--resume",
             "--output-dir", str(tmp_path), *mode],
        )
        assert result.exit_code == 1, result.stdout
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "LOGTO_REMOVED"
        assert payload["schema_version"] == 2
        assert orchestrator.FINAL_LOGTO_TAG in payload["error_message"]
        self._assert_resume_refusal(payload, state_path, railway=deploy_target != "render")
        assert called == []
        assert state_path.read_bytes() == before
        assert sorted(p.name for p in (tmp_path / "foo").iterdir()) == [
            ".bootstrap-state.json"
        ]

    @staticmethod
    def _assert_resume_refusal(payload, state_path, *, railway):
        # Same envelope as the orchestrator's refusal: the resume checkpoint,
        # the steps the run completed, and the state file path.
        assert payload["checkpoint"] == "resume"
        assert payload["completed_steps"] == ["template"]
        assert payload["retryable"] is False
        assert str(state_path) in payload["error_message"]
        assert (
            orchestrator.RAILWAY_MANUAL_DELETE_HINT in payload["error_message"]
        ) is railway

    @pytest.mark.parametrize(
        "mode",
        [[], ["--dry-run"], ["--preflight"], ["--variant", "full"]],
        ids=["run", "dry-run", "preflight", "variant-full"],
    )
    @pytest.mark.parametrize(
        ("deploy_target", "auth_provider"),
        [("render", "google"), ("render", None), ("railway", "google")],
        ids=["render-google", "render-no-provider", "railway-google"],
    )
    def test_static_dashboard_resume_is_refused_and_keeps_state(
        self, runner, monkeypatch, tmp_path, mode, deploy_target, auth_provider
    ):
        """D2: a resumed static-dashboard run would continue as variant full and
        render a backend over the app. It is refused before every mode, and
        the state file does not change."""
        called = []
        monkeypatch.setattr(preflight, "run_preflight", lambda **_: called.append("pf"))
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app", lambda *a, **k: called.append("run")
        )
        self._write_state(
            tmp_path, deploy_target, auth_provider=auth_provider,
            variant="static-dashboard",
        )
        state_path = tmp_path / "foo" / ".bootstrap-state.json"
        before = state_path.read_bytes()
        result = runner.invoke(
            cli.app,
            ["--json", "create-app", "foo", "--resume",
             "--output-dir", str(tmp_path), *mode],
        )
        assert result.exit_code == 1, result.stdout
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "VARIANT_REMOVED"
        assert payload["schema_version"] == 2
        assert payload["variant"] == "static-dashboard"
        self._assert_resume_refusal(payload, state_path, railway=deploy_target == "railway")
        assert called == []
        assert state_path.read_bytes() == before

    def test_render_resume_with_no_auth_provider_is_not_refused(
        self, runner, seen, tmp_path
    ):
        # Render runs always used Google sign-in, so an old Render state file
        # with no auth_provider resumes.
        self._write_state(tmp_path, "render", auth_provider=None)
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--resume", "--output-dir", str(tmp_path)]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"

    @pytest.mark.parametrize("mode", [[], ["--dry-run"], ["--preflight"]],
                             ids=["run", "dry-run", "preflight"])
    def test_unknown_variant_is_refused_in_every_mode(
        self, runner, monkeypatch, mode
    ):
        called = []
        monkeypatch.setattr(preflight, "run_preflight", lambda **_: called.append("pf"))
        monkeypatch.setattr(
            orchestrator, "orchestrate_create_app", lambda *a, **k: called.append("run")
        )
        result = runner.invoke(
            cli.app, ["--json", "create-app", "foo", "--variant", "bogus", *mode]
        )
        assert result.exit_code == 1, result.stdout
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "INVALID_VARIANT"
        assert payload["retryable"] is False
        assert called == []

    def test_bare_resume_of_render_state_resolves_to_render(
        self, runner, seen, tmp_path
    ):
        self._write_state(tmp_path, "render")
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--resume", "--output-dir", str(tmp_path)]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"

    def test_bare_resume_without_state_keeps_render_default(
        self, runner, seen, tmp_path
    ):
        result = runner.invoke(
            cli.app, ["create-app", "foo", "--resume", "--output-dir", str(tmp_path)]
        )
        assert result.exit_code == 0, result.stderr
        assert seen["deploy_target"] == "render"

    def test_explicit_target_differing_from_state_is_mismatch(
        self, runner, monkeypatch, tmp_path
    ):
        # The real orchestrator runs here. Preflight is stubbed so no live
        # check can run.
        monkeypatch.delenv("RAILWAY_WORKSPACE", raising=False)
        monkeypatch.setattr(
            preflight,
            "run_preflight",
            lambda **_: {"status": "success", "checkpoint": "preflight"},
        )
        self._write_state(tmp_path, "railway")
        result = runner.invoke(
            cli.app,
            [
                "--json",
                "create-app",
                "foo",
                "--resume",
                "--deploy-target",
                "render",
                "--output-dir",
                str(tmp_path),
            ],
        )
        assert result.exit_code == 1, result.stderr
        payload = json.loads(result.stdout)
        assert payload["error_code"] == "DEPLOY_TARGET_MISMATCH"
        assert payload["retryable"] is False

    def test_human_mode_prints_blueprint_link(self, runner, monkeypatch):
        url = "https://render.com/deploy?repo=https://github.com/example-owner/foo"

        def _spy(slug, **kwargs):
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": "full",
                "scaffolded_by": "manual",
                "deploy_target": "render",
                "github": None,
                "railway": None,
                "render": {"blueprint_url": url, "next_step": "Open the link."},
                "auth": {"status": "not_configured", "next_step": "Run auth."},
                "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        result = runner.invoke(cli.app, ["create-app", "foo"])
        assert result.exit_code == 0, result.stderr
        out = plain(result.stderr)
        assert url in out
        assert out.index("Scaffolded foo") < out.index(url)

    def test_human_mode_prints_next_step_without_repo(self, runner, monkeypatch):
        def _spy(slug, **kwargs):
            return {
                "schema_version": 2,
                "status": "success",
                "app_slug": slug,
                "variant": "full",
                "scaffolded_by": "manual",
                "deploy_target": "render",
                "github": None,
                "railway": None,
                "render": {"blueprint_url": None, "next_step": "Push the repo first."},
                "auth": {"status": "not_configured", "next_step": "Run auth."},
                "completed_steps": [],
            }

        monkeypatch.setattr(orchestrator, "orchestrate_create_app", _spy)
        result = runner.invoke(cli.app, ["create-app", "foo", "--no-github"])
        assert result.exit_code == 0, result.stderr
        assert "Push the repo first." in plain(result.stderr)


class TestPreflightDeployTarget:
    """--preflight uses the same KTD11 target resolution as create-app."""

    @pytest.fixture
    def captured(self, monkeypatch):
        captured: dict[str, object] = {}

        def _capture(**kwargs):
            captured.update(kwargs)
            return {"status": "success", "checkpoint": "preflight"}

        monkeypatch.delenv("RAILWAY_WORKSPACE", raising=False)
        monkeypatch.setattr(preflight, "run_preflight", _capture)
        return captured

    def test_preflight_defaults_to_render(self, runner, captured):
        result = runner.invoke(cli.app, ["create-app", "foo", "--preflight"])
        assert result.exit_code == 0, result.stderr
        assert captured["deploy_target"] == "render"
        assert captured["with_deploy"] is True
        assert captured["railway_workspace"] is None

    def test_resume_preflight_uses_the_recorded_workspace(
        self, runner, captured, monkeypatch
    ):
        """`--resume --preflight` must check what `--resume` will do."""
        from datetime import UTC, datetime

        from agentic_app_bootstrap.bootstrap.state import BootstrapState

        recorded = BootstrapState(
            app_slug="foo",
            variant="full",
            scaffolded_by="manual",
            created_at=datetime.now(tz=UTC),
            checkpoints={"railway": True},
            resource_ids={"railway_project_id": "proj-1"},
            deploy_target="railway",
            auth_provider="google",
            railway_workspace="First WS",
        )
        monkeypatch.setattr(
            orchestrator, "recorded_bootstrap_state", lambda *a, **k: recorded
        )
        result = runner.invoke(cli.app, ["create-app", "foo", "--resume", "--preflight"])
        assert result.exit_code == 0, result.stderr
        assert captured["deploy_target"] == "railway"
        assert captured["railway_workspace"] == "First WS"
        assert captured["railway_project_known"] is True

    def test_preflight_railway_workspace_selects_railway(self, runner, captured):
        result = runner.invoke(
            cli.app,
            # The legacy Railway flags select the Railway target.
            ["create-app", "foo", "--preflight", "--railway-workspace", "x", "--no-frontend"],
        )
        assert result.exit_code == 0, result.stderr
        assert captured["deploy_target"] == "railway"
        assert captured["railway_workspace"] == "x"

    def test_preflight_render_conflict_is_usage_error(self, runner, captured):
        result = runner.invoke(
            cli.app,
            ["create-app", "foo", "--preflight", "--deploy-target", "render", "--no-railway"],
        )
        assert result.exit_code == 1
        assert captured == {}
