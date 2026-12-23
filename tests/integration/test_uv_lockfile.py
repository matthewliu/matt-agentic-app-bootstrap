"""A generated app's uv.lock passes the locked install, and a stale one fails.

This test runs the real template and the real uv, so it needs uv on PATH and
the package index. It skips without uv. The Dockerfile and CI of the app run
`uv sync --locked`; this test proves that command accepts a fresh lock and
stops on a lock that no longer matches pyproject.toml.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv on PATH"),
]

APP = "uvlock-app"


def _uv(app, *args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    # Drop the test runner's virtual environment and uv settings, so uv uses
    # the app's own .venv and its default behavior.
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "VIRTUAL_ENV" and not key.startswith("UV_")
    }
    return subprocess.run(
        ["uv", *args], cwd=app, capture_output=True, text=True, env=env, timeout=timeout
    )


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    from tests.conftest import COPIER_BIN, TEMPLATE_DIR  # noqa: PLC0415

    dst = tmp_path_factory.mktemp("uvlock")
    subprocess.run(
        [
            COPIER_BIN, "copy", str(TEMPLATE_DIR), str(dst),
            "--trust", "--skip-tasks", "--defaults",
            "--data", f"app_name={APP}",
            "--data", "app_description=uv lock check",
            "--data", "include_frontend=false",
            "--data", "github_user=testuser",
            "--data", "auth_provider=google",
            "--data", "deploy_target=render",
            "--data", "file_config=true",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return dst / APP


def test_fresh_lock_installs_and_a_stale_lock_fails(app):
    locked = _uv(app, "lock")
    assert locked.returncode == 0, locked.stderr
    assert (app / "uv.lock").exists()

    # The CI install: exact locked versions with the dev extra.
    sync = _uv(app, "sync", "--locked", "--extra", "dev")
    assert sync.returncode == 0, sync.stderr
    # CI then runs its tools through `uv run`. That must keep the dev extra.
    for tool in ("pytest", "ruff"):
        ran = _uv(app, "run", tool, "--version")
        assert ran.returncode == 0, f"uv run {tool}: {ran.stderr}"

    # A dependency added without `uv lock` makes the lock stale.
    pyproject = app / "pyproject.toml"
    text = pyproject.read_text()
    assert "dependencies = [\n" in text
    added = 'dependencies = [\n    "six>=1.16",\n'
    pyproject.write_text(text.replace("dependencies = [\n", added, 1))
    lock_before = (app / "uv.lock").read_text()

    stale = _uv(app, "sync", "--locked")
    assert stale.returncode != 0, "uv sync --locked accepted a stale uv.lock"
    # --locked checks the lock and never rewrites it.
    assert (app / "uv.lock").read_text() == lock_before
