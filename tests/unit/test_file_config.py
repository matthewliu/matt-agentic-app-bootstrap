"""Check the config contract in a generated Google app."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


def load_config(app_dir, monkeypatch):
    monkeypatch.chdir(app_dir)
    files_spec = importlib.util.spec_from_file_location(
        "app.config_files", app_dir / "app/config_files.py"
    )
    files = importlib.util.module_from_spec(files_spec)
    monkeypatch.setitem(sys.modules, files_spec.name, files)
    files_spec.loader.exec_module(files)
    spec = importlib.util.spec_from_file_location("test_app_config", app_dir / "app/config.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_render_app_uses_config_for_policy_and_environment_for_secrets(copier_copy, monkeypatch):
    app_dir = copier_copy(auth_provider="google", deploy_target="render", file_config=True)
    with (app_dir / "config/render.toml").open("a") as config:
        config.write('auth_allowed_emails = "tester@example.com"\n')
    (app_dir / ".env").write_text("GOOGLE_CLIENT_SECRET=local-fixture\nCLI_KEY_TTL_DAYS=1\n")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://test-app.onrender.com")
    monkeypatch.setenv("AUTH_ALLOWED_EMAILS", "other@example.com")
    monkeypatch.setenv("APP_BASE_URL", "https://untrusted.example.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "render-fixture")
    cfg = load_config(app_dir, monkeypatch)

    assert cfg.auth_settings.auth_allowed_emails == "tester@example.com"
    assert cfg.auth_settings.app_base_url == ""
    assert cfg.auth_settings.google_client_secret == "render-fixture"
    assert cfg.auth_settings.cli_key_ttl_days == 365
    assert cfg.settings.cors_origins_list == ["https://test-app.onrender.com"]
    assert "COPY config/ config/" in (app_dir / "Dockerfile").read_text()
    blueprint = yaml.safe_load((app_dir / "render.yaml").read_text())
    assert {item["key"] for item in blueprint["services"][0]["envVars"]} == {
        "DATABASE_URL", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "SESSION_SECRET",
        "AGENT_CREDENTIALS", "TELEMETRY_ID_SECRET",
    }
    result = subprocess.run(
        [str(Path(sys.executable).with_name("ruff")), "check", "."],
        cwd=app_dir,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_config_rejects_secret_fields(copier_copy, monkeypatch):
    app_dir = copier_copy(auth_provider="google", deploy_target="render", file_config=True)
    (app_dir / "config/app.toml").write_text('[auth]\ngoogle_client_secret = "invalid-fixture"\n')
    monkeypatch.delenv("RENDER", raising=False)
    with pytest.raises(ValueError, match="google_client_secret") as exc:
        load_config(app_dir, monkeypatch)
    assert "invalid-fixture" not in str(exc.value)


def test_railway_uses_only_its_public_origin_by_default(copier_copy, monkeypatch):
    app_dir = copier_copy(auth_provider="google", deploy_target="railway", file_config=True)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "example-environment")
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "test-app.up.railway.app")
    monkeypatch.setenv("CORS_ORIGINS", "https://untrusted.example.com")
    cfg = load_config(app_dir, monkeypatch)

    assert cfg.auth_settings.app_base_url == ""
    assert cfg.auth_settings.hosting_origin == "https://test-app.up.railway.app"
    assert cfg.settings.cors_origins_list == ["https://test-app.up.railway.app"]
    assert not (app_dir / "config/render.toml").exists()


def test_legacy_google_copy_keeps_its_explicit_environment_contract(copier_copy):
    app_dir = copier_copy(auth_provider="google", deploy_target="render")

    assert not (app_dir / "config/app.toml").exists()
    assert "AUTH_ALLOWED_EMAILS=" in (app_dir / ".env.example").read_text()


@pytest.mark.parametrize("host", ["render", "railway"])
def test_hosted_app_cannot_inherit_local_policy(copier_copy, monkeypatch, host):
    app_dir = copier_copy(auth_provider="google", deploy_target=host, file_config=True)
    (app_dir / "config/app.toml").write_text(
        '[auth]\nauth_allowed_emails = "local@example.com"\n'
        '[app]\ncors_origins = "http://localhost:5173"\nauto_create_tables = true\n'
        '[llms_txt]\nllms_txt_public_url = "https://local.example"\n'
    )
    marker = "RENDER" if host == "render" else "RAILWAY_ENVIRONMENT_ID"
    wrong_origin = "RAILWAY_PUBLIC_DOMAIN" if host == "render" else "RENDER_EXTERNAL_URL"
    monkeypatch.setenv(marker, "true")
    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setenv(wrong_origin, "https://wrong.example")

    cfg = load_config(app_dir, monkeypatch)
    assert cfg.auth_settings.auth_allowed_emails == ""
    assert cfg.auth_settings.hosting_origin == ""
    assert cfg.settings.cors_origins_list == []
    assert not cfg.settings.auto_create_tables
    assert cfg.llms_txt_settings.llms_txt_public_url == ""
