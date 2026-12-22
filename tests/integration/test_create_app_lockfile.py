"""create-app writes a pnpm-lock.yaml that the app's frozen install accepts.

This test runs the real template and the real ``pnpm install --lockfile-only``,
so it needs pnpm 10 and the npm registry. It skips without pnpm 10. The
Bootstrap CI wheel job installs pnpm 10 and runs the same check on an
installed wheel.
"""

from __future__ import annotations

import subprocess

import pytest

from agentic_app_bootstrap.bootstrap import orchestrator, pnpm

pytestmark = pytest.mark.skipif(
    pnpm.check_pnpm() is not None, reason=f"needs pnpm {pnpm.PNPM_MAJOR} on PATH"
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
    assert result["completed_steps"] == ["template", "lockfile"]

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
