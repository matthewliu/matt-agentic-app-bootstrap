"""No part of agentic-core or a generated app reads ``~/.agentic-apps.env``.

That file was shared by every app on the machine, so one value in it reached
every app. A ``CORS_ORIGINS`` or ``DATABASE_URL`` there overrode each app's own
default. Generated apps read only their own ``.env`` and the process
environment. The CLI reads no settings file at all (D10): its credentials are
the ``gh``, ``render``, and ``railway`` logins.
"""

import os
from pathlib import Path

import pytest

from agentic_app_bootstrap import cli

SHARED_NAME = ".agentic-apps.env"
REPO_ROOT = Path(__file__).parents[2]


def _unset(monkeypatch, *names):
    """Unset names so that monkeypatch restores "unset" even if a test fails."""
    for name in names:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)


@pytest.mark.parametrize(
    "shape",
    [
        {"deploy_target": "render", "include_frontend": True},
        {"deploy_target": "render", "include_frontend": False},
        {"deploy_target": "railway", "include_frontend": True},
        {"deploy_target": "railway", "include_frontend": False},
    ],
    ids=["render-frontend", "render-backend", "railway-frontend", "railway-backend"],
)
def test_generated_app_never_names_the_shared_env_file(copier_copy, shape):
    app_dir = copier_copy(**shape)
    for path in app_dir.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        assert "agentic-apps.env" not in text, path


def test_every_settings_class_reads_only_dot_env(copier_copy):
    config = (copier_copy() / "app" / "config.py").read_text()
    env_files = [line.strip() for line in config.splitlines() if '"env_file"' in line]
    # One env_file per settings class, so a class without one cannot slip through.
    assert env_files
    assert len(env_files) == config.count("(BaseSettings):"), env_files
    assert all(line == '"env_file": ".env",' for line in env_files), env_files
    assert "Path.home()" not in config


def test_cli_has_no_env_file_loader():
    """D10: the CLI reads no settings file, not even the checkout's ./.env."""
    assert not hasattr(cli, "_load_env_files")
    source_dir = REPO_ROOT / "agentic_app_bootstrap"
    for path in source_dir.rglob("*.py"):
        text = path.read_text()
        assert "dotenv" not in text, path
        assert "agentic-apps.env" not in text, path


def test_create_app_does_not_read_a_dot_env_file(tmp_path, monkeypatch):
    """A ./.env in the folder where the CLI runs changes nothing: its values
    never reach os.environ or the orchestrator."""
    from typer.testing import CliRunner

    names = ("AGC_TEST_FROM_DOTENV", "GITHUB_USER", "RAILWAY_WORKSPACE", "LOGTO_M2M_APP_ID")
    (tmp_path / ".env").write_text("".join(f"{name}=from-dotenv\n" for name in names))
    (tmp_path / SHARED_NAME).write_text("AGC_TEST_FROM_HOME=leaked\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    _unset(monkeypatch, "AGC_TEST_FROM_HOME", *names)
    seen: dict = {}

    def fake_orchestrate(slug, **kwargs):
        seen["env"] = {name: os.environ.get(name) for name in (*names, "AGC_TEST_FROM_HOME")}
        seen["kwargs"] = kwargs
        return {
            "schema_version": 2, "status": "success", "app_slug": slug,
            "variant": "full", "scaffolded_by": "manual", "dry_run": True,
        }

    monkeypatch.setattr(cli.orchestrator, "orchestrate_create_app", fake_orchestrate)
    result = CliRunner().invoke(cli.app, ["--json", "create-app", "foo", "--dry-run"])

    assert result.exit_code == 0, result.stdout
    assert set(seen["env"].values()) == {None}
    assert seen["kwargs"]["deploy_target"] == "render"
    assert seen["kwargs"]["railway_workspace"] is None
