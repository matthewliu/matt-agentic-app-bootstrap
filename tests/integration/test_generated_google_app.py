"""Generate a Google sign-in app and run its own test suite and linter.

The generated suite plays Google with a local fake provider, so this test
makes no network call apart from `pip install`.
"""

import shutil
import subprocess
import sys

import pytest


CASES = {
    "legacy-config": {"include_frontend": "false", "file_config": "false"},
    "file-config": {"include_frontend": "false", "file_config": "true"},
    # The Expo backend: native sign-in, static web serving, and migrations 003 and 004.
    # Env config also covers the MOBILE_REDIRECT_URI settings branch.
    "expo-env-config": {
        "include_frontend": "true", "frontend_framework": "expo", "file_config": "false",
    },
}


@pytest.fixture(scope="module", params=sorted(CASES))
def google_app(tmp_path_factory, request):
    from tests.conftest import COPIER_BIN, TEMPLATE_DIR

    dst = tmp_path_factory.mktemp("google-integration")
    app_name = "google-integ-app"
    app_dir = dst / app_name
    cmd = [
        COPIER_BIN, "copy", str(TEMPLATE_DIR), str(dst),
        "--trust", "--skip-tasks", "--defaults",
        "--data", f"app_name={app_name}",
        "--data", "auth_provider=google",
        "--data", "deploy_target=render",
    ]
    for key, value in CASES[request.param].items():
        cmd += ["--data", f"{key}={value}"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, f"copier copy failed: {result.stderr}"

    venv_dir = app_dir / ".venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True, timeout=60)
    result = subprocess.run(
        [str(venv_dir / "bin" / "pip"), "install", "-e", ".[dev]"],
        capture_output=True,
        text=True,
        cwd=str(app_dir),
        timeout=300,
    )
    assert result.returncode == 0, f"pip install failed: {result.stderr}"
    return app_dir


def test_generated_google_app_tests_pass(google_app):
    result = subprocess.run(
        [str(google_app / ".venv" / "bin" / "pytest"), "tests/", "-q", "--tb=short"],
        capture_output=True,
        text=True,
        cwd=str(google_app),
        timeout=180,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    # The sign-in, agent key, and CLI login suites ran, not just the profile route tests.
    collected = subprocess.run(
        [str(google_app / ".venv" / "bin" / "pytest"), "tests/", "--co", "-q"],
        capture_output=True,
        text=True,
        cwd=str(google_app),
        timeout=60,
    ).stdout
    for suite in (
        "test_google_auth.py",
        "test_agent_keys.py",
        "test_cli_login.py",
        "test_cli_pages.py",
        "test_cli_login_client.py",
    ):
        assert suite in collected, suite
    if (google_app / "client").is_dir():
        for suite in ("test_native_auth.py", "test_web_client.py", "test_migration_heads.py"):
            assert suite in collected, suite


def test_generated_expo_app_tests_pass_with_a_web_build(google_app):
    """With client/dist present, app.main serves the web build.

    A route a test adds after import must still win, and an API path must
    never reach the web build. The stub has the files that
    `pnpm --filter client export:web` writes and that the server reads.
    """
    if not (google_app / "client").is_dir():
        pytest.skip("Expo apps only")
    dist = google_app / "client" / "dist"
    assert not dist.exists()
    (dist / "_expo" / "static" / "js").mkdir(parents=True)
    (dist / "_expo" / "static" / "js" / "entry.js").write_text("console.log(1)")
    (dist / "index.html").write_text("<h1>Landing</h1>")
    (dist / "+not-found.html").write_text("<h1>Page not found</h1>")
    try:
        result = subprocess.run(
            [str(google_app / ".venv" / "bin" / "pytest"), "tests/", "-q", "--tb=short"],
            capture_output=True,
            text=True,
            cwd=str(google_app),
            timeout=180,
        )
    finally:
        shutil.rmtree(dist)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_generated_app_tests_pass_after_the_app_lists_a_public_page(google_app):
    """The app README and the page recipes tell a builder to add entries to
    PUBLIC_PAGES. The app's own tests must still pass after that edit."""
    route = google_app / "app" / "routes" / "llms_txt.py"
    original = route.read_text()
    empty = "PUBLIC_PAGES: list[PublicPage] = []\n"
    assert original.count(empty) == 1
    listed = 'PUBLIC_PAGES: list[PublicPage] = [PublicPage("/pricing", "Pricing", "Plans.")]\n'
    route.write_text(original.replace(empty, listed))
    suites = ["tests/integration/test_llms_txt.py"]
    if (google_app / "client").is_dir():
        suites.append("tests/integration/test_web_client.py")
    try:
        result = subprocess.run(
            [str(google_app / ".venv" / "bin" / "pytest"), *suites, "-q", "--tb=short"],
            capture_output=True,
            text=True,
            cwd=str(google_app),
            timeout=180,
        )
    finally:
        route.write_text(original)
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_generated_google_app_passes_ruff(google_app):
    result = subprocess.run(
        [str(google_app / ".venv" / "bin" / "ruff"), "check", "."],
        capture_output=True,
        text=True,
        cwd=str(google_app),
        timeout=60,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"


def test_generated_settings_ignore_a_shared_home_env_file(google_app, tmp_path):
    """A ``~/.agentic-apps.env`` must not reach a generated app.

    The old shared file let one ``CORS_ORIGINS`` or ``DATABASE_URL`` value
    configure every app on the machine. The run starts from an empty
    environment with only ``HOME`` and ``PATH`` set, plus the Render URL.
    """
    home = tmp_path / "home"
    home.mkdir()
    (home / ".agentic-apps.env").write_text(
        "CORS_ORIGINS=https://attacker.example\n"
        "DATABASE_URL=postgresql://shared@shared-host/shared\n"
    )
    code = (
        "from app.config import settings; "
        "print(settings.cors_origins_list); print(settings.database_url)"
    )
    result = subprocess.run(
        [str(google_app / ".venv" / "bin" / "python"), "-c", code],
        cwd=str(google_app), capture_output=True, text=True, timeout=60,
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "RENDER": "true",
            "RENDER_EXTERNAL_URL": "https://gapp.onrender.com",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "attacker.example" not in result.stdout
    assert "shared-host" not in result.stdout
    assert "['https://gapp.onrender.com']" in result.stdout
    assert "postgresql+asyncpg://localhost:5432/google_integ_app" in result.stdout
