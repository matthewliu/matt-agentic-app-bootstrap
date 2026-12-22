"""The `auth_provider` answer: Google sign-in for every app; Logto is refused.

Rendering checks only. tests/integration/test_generated_google_app.py runs a
generated Google app's own test suite.
"""

import json

import pytest
import yaml


GOOGLE_ONLY = [
    "app/auth/agent_keys.py",
    "app/auth/key_store.py",
    "app/db/migrations/versions/002_cli_login.py",
    "tests/unit/test_cli_login_models.py",
    "app/routes/auth.py",
    "app/routes/cli_login.py",
    "app/services/cli_login_service.py",
    "app/routes/cli_pages.py",
    "app/cli/config.py",
    "app/cli/commands/auth.py",
    "tests/google_fake.py",
    "tests/integration/test_google_auth.py",
    "tests/integration/test_agent_keys.py",
    "tests/integration/test_cli_login.py",
    "tests/integration/test_cli_pages.py",
    "tests/unit/test_cli_login_client.py",
]
# Files only a Logto app had. The template no longer renders them.
LOGTO_ONLY = [
    "tests/integration/test_auth_not_configured.py",
    "tests/unit/test_auth_middleware.py",
]
LOGTO_REFUSAL = "no longer has Logto sign-in"


@pytest.fixture
def google_app(copier_copy):
    return copier_copy(
        app_name="gapp",
        include_frontend=True,
        auth_provider="google",
        deploy_target="render",
    )


class TestGoogleRender:
    def test_google_files_exist_and_logto_files_do_not(self, google_app):
        for path in GOOGLE_ONLY:
            assert (google_app / path).is_file(), path
        for path in LOGTO_ONLY:
            assert not (google_app / path).exists(), path
        assert not (google_app / "mobile").exists()

    def test_no_logto_code_or_dependency(self, google_app):
        middleware = (google_app / "app/auth/middleware.py").read_text()
        assert "logto_" not in middleware and "jwks" not in middleware.lower()
        pkg = json.loads((google_app / "client/package.json").read_text())
        assert not any("logto" in dep for dep in pkg["dependencies"])
        dockerfile = (google_app / "Dockerfile").read_text()
        assert "VITE_LOGTO" not in dockerfile
        config = (google_app / "app/config.py").read_text()
        assert "logto_" not in config
        # `requests` and `filelock` served only the removed Logto code.
        pyproject = (google_app / "pyproject.toml").read_text()
        assert '"requests' not in pyproject and '"filelock' not in pyproject

    def test_backend_depends_on_authlib(self, google_app):
        pyproject = (google_app / "pyproject.toml").read_text()
        assert '"authlib>=1.9.5,<1.10"' in pyproject
        assert '"itsdangerous>=2.1"' in pyproject

    def test_google_settings_never_load_from_the_shared_env_file(self, google_app):
        config = (google_app / "app/config.py").read_text()
        auth_part = config.split("class AuthSettings", 1)[1]
        assert '"env_file": ".env"' in auth_part

    def test_least_scopes_and_pkce(self, google_app):
        routes = (google_app / "app/routes/auth.py").read_text()
        assert 'GOOGLE_SCOPES = "openid email"' in routes
        assert '"code_challenge_method": "S256"' in routes

    def test_agent_key_files_are_git_ignored(self, google_app):
        assert "*.agent-key" in (google_app / ".gitignore").read_text()

    def test_blueprint_declares_google_settings_without_values(self, google_app):
        blueprint = yaml.safe_load((google_app / "render.yaml").read_text())
        env = {v["key"]: v for v in blueprint["services"][0]["envVars"]}
        for key in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "AUTH_ALLOWED_EMAILS",
                    "AGENT_CREDENTIALS"):
            assert env[key] == {"key": key, "sync": False}
        assert env["SESSION_SECRET"] == {"key": "SESSION_SECRET", "generateValue": True}
        # The `login` rate limits read the client IP from this header on Render.
        assert env["CLIENT_IP_HEADER"] == {"key": "CLIENT_IP_HEADER", "value": "cf-connecting-ip"}
        assert env["DATABASE_URL"]["fromDatabase"]["property"] == "connectionString"

    @pytest.mark.parametrize(
        ("variant", "with_db"),
        [("full", True), ("lightweight-api", False)],
    )
    def test_blueprint_generates_telemetry_secret(self, copier_copy, variant, with_db):
        app = copier_copy(
            app_name="telemetry-app",
            variant=variant,
            with_db=with_db,
            auth_provider="google",
            deploy_target="render",
        )
        blueprint = yaml.safe_load((app / "render.yaml").read_text())
        entries = [
            var for var in blueprint["services"][0]["envVars"]
            if var["key"] == "TELEMETRY_ID_SECRET"
        ]
        assert entries == [{"key": "TELEMETRY_ID_SECRET", "generateValue": True}]

    def test_env_example_has_no_logto_and_no_values(self, google_app):
        text = (google_app / ".env.example").read_text()
        assert "LOGTO_" not in text
        for line in text.splitlines():
            if line.startswith(("GOOGLE_CLIENT_SECRET=", "SESSION_SECRET=", "AGENT_CREDENTIALS=")):
                assert line.endswith("="), line


class TestLogtoIsRefused:
    """The Copier default stays `logto` so `copier update` never silently turns
    an old Logto app into a Google app. The validator refuses it instead."""

    @pytest.mark.parametrize("answer", [None, "logto"], ids=["default", "explicit"])
    @pytest.mark.parametrize("deploy_target", ["render", None], ids=["render", "no-target"])
    def test_logto_answer_is_refused_and_renders_nothing(
        self, copier_copy, tmp_path, answer, deploy_target
    ):
        # No target answer means the railway default, as on an old Logto app:
        # the Logto refusal comes first, because Copier asks auth_provider first.
        with pytest.raises(RuntimeError, match=LOGTO_REFUSAL) as excinfo:
            copier_copy(app_name="lapp", auth_provider=answer, deploy_target=deploy_target)
        assert "logto-final" in str(excinfo.value)
        assert not (tmp_path / "output" / "lapp" / "app").exists()


def test_google_default_has_no_mobile(copier_copy):
    app = copier_copy(app_name="gdefault", include_frontend=True, auth_provider="google")
    assert not (app / "mobile").exists()


# ---------------------------------------------------------------------------
# Docs of the default (Render + Google) app
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "doc", ["README.md", "CLAUDE.md", "AGENTS.md", "PRODUCT.md", ".env.example"]
)
def test_google_render_docs_never_mention_railway_or_logto_setup(google_app, doc):
    content = (google_app / doc).read_text()
    assert "railway" not in content.lower(), doc
    assert "LOGTO_APP_ID" not in content and "VITE_LOGTO" not in content, doc


def test_google_readme_points_to_machine_credential_and_two_step_revocation(google_app):
    readme = (google_app / "README.md").read_text()
    assert "Check the CLI section" not in readme
    # The CLI and MCP client send agent keys (PR #11). The stale limit must not return.
    assert "do not send agent keys yet" not in readme
    assert "### Machine credential" in readme
    assert 'See "Machine credential"' in readme
    assert "remove every `AGENT_CREDENTIALS` entry" in readme


# ---------------------------------------------------------------------------
# app/config.py: no Logto text and no extra blank lines in Google apps (D5)
# ---------------------------------------------------------------------------


def test_google_config_has_no_logto_text_and_one_blank_line(google_app):
    config = (google_app / "app" / "config.py").read_text()
    assert "logto" not in config.lower()
    assert "# app's own `.env`. No file that other apps share is read" in config
    # Exactly one blank line between the database setting and the CORS block.
    assert '"postgresql+asyncpg://localhost:5432/gapp"\n\n    # CORS\n' in config
