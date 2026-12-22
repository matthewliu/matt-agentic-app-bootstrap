"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.pnpm`.

``write_lockfile`` runs ``pnpm install --lockfile-only`` in the rendered app
before the first push. These tests stub ``subprocess.run``; the integration
test ``tests/integration/test_create_app_lockfile.py`` runs the real pnpm.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from agentic_app_bootstrap.bootstrap import pnpm

TEMPLATE_APP = (
    Path(__file__).resolve().parents[2] / "templates" / "mini-app" / "template" / "{{ app_name }}"
)


def _proc(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def test_write_lockfile_runs_lockfile_only_in_the_app_dir(monkeypatch, tmp_path):
    seen = {}

    def _run(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
        return _proc()

    monkeypatch.setattr(pnpm.subprocess, "run", _run)
    result = pnpm.write_lockfile(tmp_path)
    assert result == {"status": "success", "path": str(tmp_path / "pnpm-lock.yaml")}
    assert seen["argv"] == ["pnpm", "install", "--lockfile-only"]
    assert seen["cwd"] == str(tmp_path)
    assert seen["timeout"] == pnpm.DEFAULT_TIMEOUT
    assert "shell" not in seen


def test_write_lockfile_failure_is_retryable_and_keeps_the_pnpm_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pnpm.subprocess,
        "run",
        lambda argv, **kw: _proc(returncode=1, stderr="ERR_PNPM_FETCH_404 nope"),
    )
    result = pnpm.write_lockfile(tmp_path)
    assert result["status"] == "failed"
    assert result["error_code"] == "PNPM_LOCKFILE_FAILED"
    assert result["exit_code"] == 3
    assert result["retryable"] is True
    assert "ERR_PNPM_FETCH_404" in result["error_message"]
    assert "--resume" in result["error_message"]


def test_write_lockfile_fails_when_pnpm_exits_zero_but_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(pnpm.subprocess, "run", lambda argv, **kw: _proc())
    result = pnpm.write_lockfile(tmp_path)
    assert result["error_code"] == "PNPM_LOCKFILE_FAILED"


def test_write_lockfile_timeout_is_a_retryable_network_failure(monkeypatch, tmp_path):
    def _run(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs["timeout"])

    monkeypatch.setattr(pnpm.subprocess, "run", _run)
    result = pnpm.write_lockfile(tmp_path, timeout=7)
    assert result["error_code"] == "PNPM_LOCKFILE_FAILED"
    assert result["exit_code"] == 4
    assert result["retryable"] is True
    assert "timed out after 7s" in result["error_message"]


def test_pnpm_major_matches_the_generated_dockerfile_and_ci():
    """The lockfile that create-app writes must pass the frozen install in
    the app's Dockerfile and CI, so all three use one pnpm major."""
    dockerfile = (TEMPLATE_APP / "Dockerfile.jinja").read_text()
    ci = (TEMPLATE_APP / ".github" / "workflows" / "ci.yml.jinja").read_text()
    assert re.findall(r"pnpm@(\d+)", dockerfile) == [str(pnpm.PNPM_MAJOR)]
    setup = re.search(r"pnpm/action-setup@v\d+\s*\n\s*with:\s*\n\s*version:\s*(\d+)", ci)
    assert setup is not None
    assert setup.group(1) == str(pnpm.PNPM_MAJOR)
