"""create-app writes lockfiles that the app's locked installs accept.

This test runs the real template, the real ``uv lock``, and the real
``pnpm install --lockfile-only``, so it needs uv, pnpm 10, the package index,
and the npm registry. It skips without uv or pnpm 10. The Bootstrap CI wheel
job installs both and runs the same checks on an installed wheel.
"""

from __future__ import annotations

import subprocess

import pytest

from agentic_app_bootstrap.bootstrap import orchestrator, pnpm, uv

pytestmark = pytest.mark.skipif(
    pnpm.check_pnpm() is not None or uv.check_uv() is not None,
    reason=f"needs pnpm {pnpm.PNPM_MAJOR} and uv on PATH",
)


def test_expo_app_gets_a_lockfile_that_a_frozen_install_accepts(tmp_path):
    result = orchestrator.orchestrate_create_app(
        slug="lockapp",
        description="Lockfile check",
        with_github=False,
        with_deploy=False,
        output_dir=tmp_path,
        state_path=tmp_path / ".bootstrap-state.json",
        scaffolded_by="manual",
        raise_on_failure=False,
    )
    assert result["status"] == "success", result
    assert result["completed_steps"] == ["template", "uv_lock", "lockfile"]

    app = tmp_path / "lockapp"
    lockfile = app / "pnpm-lock.yaml"
    assert lockfile.read_text().startswith("lockfileVersion: '9.0'")
    # --lockfile-only resolves versions and installs nothing.
    assert not (app / "node_modules").exists()
    assert not (app / "client" / "node_modules").exists()

    frozen = subprocess.run(
        ["pnpm", "install", "--frozen-lockfile", "--lockfile-only"],
        cwd=app,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert frozen.returncode == 0, frozen.stderr or frozen.stdout

    # `uv lock` writes uv.lock and creates no virtual environment.
    assert (app / "uv.lock").is_file()
    assert not (app / ".venv").exists()
    check = subprocess.run(
        ["uv", "lock", "--check"],
        cwd=app,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert check.returncode == 0, check.stderr or check.stdout
