"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.uv`.

``write_lockfile`` runs ``uv lock`` in the rendered app before the first
push. ``check_uv`` is the preflight check. These tests stub
``shutil.which`` and ``subprocess.run``; the integration test
``tests/integration/test_uv_lockfile.py`` runs the real uv.
"""

from __future__ import annotations

import subprocess

import pytest

from agentic_app_bootstrap.bootstrap import preflight, uv


def _proc(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


# ---------------------------------------------------------------------------
# write_lockfile
# ---------------------------------------------------------------------------


def test_write_lockfile_runs_uv_lock_in_the_app_dir(monkeypatch, tmp_path):
    seen = {}

    def _run(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        (tmp_path / "uv.lock").write_text("version = 1\n")
        return _proc()

    monkeypatch.setattr(uv.subprocess, "run", _run)
    result = uv.write_lockfile(tmp_path)
    assert result == {"status": "success", "path": str(tmp_path / "uv.lock")}
    assert seen["argv"] == ["uv", "lock"]
    assert seen["cwd"] == str(tmp_path)
    assert seen["timeout"] == uv.DEFAULT_TIMEOUT
    assert "shell" not in seen


def test_write_lockfile_failure_is_retryable_and_keeps_the_uv_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        uv.subprocess,
        "run",
        lambda argv, **kw: _proc(returncode=1, stderr="error: No solution found"),
    )
    result = uv.write_lockfile(tmp_path)
    assert result["status"] == "failed"
    assert result["error_code"] == "UV_LOCKFILE_FAILED"
    assert result["exit_code"] == 3
    assert result["retryable"] is True
    assert "No solution found" in result["error_message"]
    assert "--resume" in result["error_message"]


def test_write_lockfile_fails_when_uv_exits_zero_but_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(uv.subprocess, "run", lambda argv, **kw: _proc())
    result = uv.write_lockfile(tmp_path)
    assert result["error_code"] == "UV_LOCKFILE_FAILED"
    assert result["retryable"] is True


def test_write_lockfile_timeout_is_a_retryable_network_failure(monkeypatch, tmp_path):
    def _run(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs["timeout"])

    monkeypatch.setattr(uv.subprocess, "run", _run)
    result = uv.write_lockfile(tmp_path, timeout=7)
    assert result["error_code"] == "UV_LOCKFILE_FAILED"
    assert result["exit_code"] == 4
    assert result["retryable"] is True
    assert "timed out after 7s" in result["error_message"]


def test_write_lockfile_oserror_is_retryable(monkeypatch, tmp_path):
    def _run(argv, **kwargs):
        raise FileNotFoundError("uv")

    monkeypatch.setattr(uv.subprocess, "run", _run)
    result = uv.write_lockfile(tmp_path)
    assert result["error_code"] == "UV_LOCKFILE_FAILED"
    assert result["exit_code"] == 5
    assert result["retryable"] is True


# ---------------------------------------------------------------------------
# check_uv and preflight
# ---------------------------------------------------------------------------


def _uv_env(monkeypatch, *, which, version_proc=None, version_raises=None):
    """Stub ``shutil.which`` and ``subprocess.run`` for the uv check only."""
    monkeypatch.setattr(uv.shutil, "which", lambda name: which if name == "uv" else None)

    def _run(argv, **kwargs):
        assert argv == ["uv", "--version"]
        if version_raises is not None:
            raise version_raises
        return version_proc

    monkeypatch.setattr(uv.subprocess, "run", _run)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("uv 0.13.7 (Homebrew 2026-11-03 aarch64-apple-darwin)\n", (0, 13, 7)),
        ("uv 0.14.0\n", (0, 14, 0)),
        ("uv 1.2.3 (abc 2027-01-01)", (1, 2, 3)),
        ("", None),
        ("not a version", None),
    ],
)
def test_parse_version(text, expected):
    assert uv.parse_version(text) == expected


@pytest.mark.parametrize(
    "stdout",
    [
        "uv 0.13.0\n",
        "uv 0.13.7 (Homebrew 2026-11-03 aarch64-apple-darwin)\n",
        f"uv {uv.UV_VERSION}\n",
        "uv 0.20.1\n",
        "uv 1.0.0\n",
    ],
)
def test_preflight_passes_with_uv_at_or_above_the_floor(monkeypatch, stdout):
    _uv_env(monkeypatch, which="/usr/bin/uv", version_proc=_proc(stdout=stdout))
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_uv=True)
    assert result["status"] == "success"


def test_preflight_fails_without_uv(monkeypatch):
    _uv_env(monkeypatch, which=None)
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_uv=True)
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_UV_MISSING"
    assert result["exit_code"] == 5
    assert "brew install uv" in result["error_message"]
    assert "https://astral.sh/uv/install.sh" in result["error_message"]


@pytest.mark.parametrize(
    ("stdout", "returncode"),
    [
        ("uv 0.12.9\n", 0),
        ("uv 0.4.30\n", 0),
        ("", 0),
        ("not a version\n", 0),
        ("uv 0.14.0\n", 2),
    ],
)
def test_preflight_fails_on_an_old_or_unknown_uv(monkeypatch, stdout, returncode):
    _uv_env(
        monkeypatch,
        which="/usr/bin/uv",
        version_proc=_proc(returncode=returncode, stdout=stdout),
    )
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_uv=True)
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_UV_VERSION"
    assert "needs uv 0.13.0 or newer" in result["error_message"]
    assert "brew upgrade uv" in result["error_message"]


def test_preflight_fails_when_uv_version_times_out(monkeypatch):
    _uv_env(
        monkeypatch,
        which="/usr/bin/uv",
        version_raises=subprocess.TimeoutExpired(cmd="uv", timeout=30),
    )
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_uv=True)
    assert result["error_code"] == "PREFLIGHT_UV_VERSION"


def test_preflight_without_with_uv_does_not_look_for_uv(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("uv must not be checked when with_uv is False")

    monkeypatch.setattr(uv, "check_uv", _boom)
    result = preflight.run_preflight(with_deploy=False, with_github=False)
    assert result["status"] == "success"


def test_uv_is_checked_before_github(monkeypatch):
    """uv is a local check: a missing uv fails before any login check runs."""
    _uv_env(monkeypatch, which=None)

    def _no_auth(*args, **kwargs):
        raise AssertionError("login checks must not run after a uv failure")

    monkeypatch.setattr(preflight, "_auth_ok", _no_auth)
    result = preflight.run_preflight(with_deploy=True, with_github=True, with_uv=True)
    assert result["error_code"] == "PREFLIGHT_UV_MISSING"


def test_min_version_is_not_newer_than_the_pinned_version():
    pinned = uv.parse_version(f"uv {uv.UV_VERSION}")
    assert pinned is not None
    assert uv.UV_MIN_VERSION <= pinned
