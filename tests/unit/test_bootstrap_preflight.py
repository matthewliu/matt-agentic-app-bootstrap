"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.preflight` (U1 / R6 / SC4).

Preflight is pure validation with NO side effects: it checks that every CLI
login the run needs is present and usable *before* the orchestrator touches
any external system. A failure
must be structural (nothing was created), so the orchestrator routes it
through ``_fail(..., retryable=False)``.

These tests monkeypatch ``shutil.which`` / ``subprocess.run`` / the Render
wrapper / env so no real ``gh`` or ``render`` binary is invoked.
"""

from __future__ import annotations

import inspect
import subprocess

import pytest

from agentic_app_bootstrap.bootstrap import pnpm, preflight


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ok_proc(returncode=0, stdout="", stderr=""):
    """A stand-in for ``subprocess.CompletedProcess``."""
    import subprocess

    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


_RENDER_WS_OK = {
    "status": "success",
    "workspace_id": "tea-dbgpa4on74is73d2vpk0",
    "workspace_name": "Example Workspace",
}


def _render_good(monkeypatch, calls=None):
    """Make the Render wrapper calls succeed and record which ones ran."""
    calls = calls if calls is not None else []

    def whoami(**k):
        calls.append("whoami")
        return {"status": "success", "email": "owner@example.com"}

    def workspace_current(**k):
        calls.append("workspace_current")
        return dict(_RENDER_WS_OK)

    monkeypatch.setattr(preflight.render, "whoami", whoami)
    monkeypatch.setattr(preflight.render, "workspace_current", workspace_current)
    return calls


def _all_good(monkeypatch, tmp_path):
    """Set up an environment where every preflight check passes. No Logto
    variable and no keystore exist: preflight needs neither."""
    monkeypatch.setattr(preflight.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(preflight.subprocess, "run", lambda *a, **k: _ok_proc(0))
    for name in ("LOGTO_M2M_APP_ID", "LOGTO_ENDPOINT", "PLATFORM_DOMAIN"):
        monkeypatch.delenv(name, raising=False)
    return _render_good(monkeypatch)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_preflight_takes_only_github_deploy_frontend_and_uv_arguments():
    """Logto sign-in and Railway were removed: preflight checks the GitHub
    and Render CLI logins, uv for the Python lock, and pnpm for an app with
    the Expo client."""
    params = set(inspect.signature(preflight.run_preflight).parameters)
    assert params == {"with_deploy", "with_github", "with_frontend", "with_uv", "timeout"}


def _pnpm_env(monkeypatch, *, which, version_proc=None, version_raises=None):
    """Stub ``shutil.which`` and ``subprocess.run`` for the pnpm check only."""
    monkeypatch.setattr(pnpm.shutil, "which", lambda name: which if name == "pnpm" else None)

    def _run(argv, **kwargs):
        assert argv == ["pnpm", "--version"]
        if version_raises is not None:
            raise version_raises
        return version_proc

    monkeypatch.setattr(pnpm.subprocess, "run", _run)


def test_frontend_preflight_passes_with_pnpm_10(monkeypatch):
    _pnpm_env(monkeypatch, which="/usr/bin/pnpm", version_proc=_ok_proc(stdout="10.34.9\n"))
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_frontend=True)
    assert result["status"] == "success"


def test_frontend_preflight_fails_without_pnpm(monkeypatch):
    _pnpm_env(monkeypatch, which=None)
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_frontend=True)
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_PNPM_MISSING"
    assert result["exit_code"] == 5
    assert "pnpm@10" in result["error_message"]
    assert "--no-frontend" in result["error_message"]


@pytest.mark.parametrize("stdout", ["9.15.0\n", "11.0.0\n", "", "not a version\n"])
def test_frontend_preflight_fails_on_another_pnpm_major(monkeypatch, stdout):
    """The Dockerfile and CI use pnpm 10. A lockfile from another major can
    fail their --frozen-lockfile install, so preflight refuses it."""
    _pnpm_env(monkeypatch, which="/usr/bin/pnpm", version_proc=_ok_proc(stdout=stdout))
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_frontend=True)
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_PNPM_VERSION"
    assert "needs pnpm 10" in result["error_message"]


def test_frontend_preflight_fails_when_pnpm_version_times_out(monkeypatch):
    _pnpm_env(
        monkeypatch,
        which="/usr/bin/pnpm",
        version_raises=subprocess.TimeoutExpired(cmd="pnpm", timeout=30),
    )
    result = preflight.run_preflight(with_deploy=False, with_github=False, with_frontend=True)
    assert result["error_code"] == "PREFLIGHT_PNPM_VERSION"


def test_without_frontend_preflight_does_not_look_for_pnpm(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("pnpm must not be checked without a frontend")

    monkeypatch.setattr(pnpm, "check_pnpm", _boom)
    result = preflight.run_preflight(with_deploy=False, with_github=False)
    assert result["status"] == "success"


def test_preflight_module_has_no_railway_code():
    source = inspect.getsource(preflight)
    assert "railway" not in source.lower()


def test_exported_logto_settings_are_ignored(monkeypatch, tmp_path):
    """A shell that still exports old Logto names changes nothing."""
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setenv("LOGTO_M2M_APP_ID", "old-admin-id")
    monkeypatch.setenv("PLATFORM_DOMAIN", "example.dev")
    assert preflight.run_preflight(with_deploy=False) == {
        "status": "success",
        "checkpoint": "preflight",
    }


def test_all_creds_present_passes(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    result = preflight.run_preflight()
    assert result["status"] == "success"


def test_preflight_success_uses_success_status(monkeypatch, tmp_path):
    """Fix 13: the success shape must use ``status == "success"`` — the same
    value the rest of the create-app contract uses — NOT an off-schema
    ``"passed"`` third status value."""
    _all_good(monkeypatch, tmp_path)
    result = preflight.run_preflight()
    assert result["status"] == "success"
    assert result["status"] != "passed"


def test_exported_railway_tokens_change_nothing(monkeypatch, tmp_path):
    """Railway support was removed: an old exported token is not read and no
    `railway` command runs."""
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setenv("RAILWAY_TOKEN", "exported")
    monkeypatch.setenv("RAILWAY_API_TOKEN", "exported")
    seen_which: list[str] = []
    seen_run: list[list[str]] = []

    def which(name):
        seen_which.append(name)
        return f"/usr/bin/{name}"

    def run(argv, *a, **k):
        seen_run.append(list(argv))
        return _ok_proc(0)

    monkeypatch.setattr(preflight.shutil, "which", which)
    monkeypatch.setattr(preflight.subprocess, "run", run)
    assert preflight.run_preflight()["status"] == "success"
    assert "railway" not in seen_which
    assert not any(argv and argv[0] == "railway" for argv in seen_run)


# ---------------------------------------------------------------------------
# Binary presence
# ---------------------------------------------------------------------------


def test_missing_gh_binary_fails(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "gh" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_GH_MISSING"


def test_missing_gh_binary_does_not_run_auth_check(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "gh" else f"/usr/bin/{name}",
    )

    def spy_run(argv, *a, **k):
        calls.append(argv)
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", spy_run)
    preflight.run_preflight()
    # gh auth status must never be shelled out when the binary is missing
    assert not any(argv and argv[0] == "gh" for argv in calls)


# ---------------------------------------------------------------------------
# Auth checks
# ---------------------------------------------------------------------------


def test_gh_logged_out_fails_with_auth_code(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)

    def run(argv, *a, **k):
        if argv[:1] == ["gh"]:
            return _ok_proc(1, stderr="You are not logged into any GitHub hosts")
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", run)
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_GH_AUTH_FAILED"


def test_gh_auth_timeout_fails(monkeypatch, tmp_path):
    import subprocess

    _all_good(monkeypatch, tmp_path)

    def run(argv, *a, **k):
        if argv[:1] == ["gh"]:
            raise subprocess.TimeoutExpired(cmd=argv, timeout=5)
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", run)
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_GH_AUTH_FAILED"


# ---------------------------------------------------------------------------
# Flag-respect: skipped providers don't demand their creds
# ---------------------------------------------------------------------------


def test_no_github_skips_gh_checks(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "gh" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(with_github=False)
    assert result["status"] == "success"


# ---------------------------------------------------------------------------
# Envelope fields
# ---------------------------------------------------------------------------


def test_failure_result_carries_exit_code_and_message(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.shutil, "which", lambda name: None if name == "gh" else f"/usr/bin/{name}"
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert isinstance(result.get("exit_code"), int)
    assert result.get("error_message")


# ---------------------------------------------------------------------------
# Render (U4 / R5 / KTD2)
# ---------------------------------------------------------------------------


def test_render_checks_pass_and_return_workspace(monkeypatch, tmp_path):
    calls = _all_good(monkeypatch, tmp_path)
    result = preflight.run_preflight()
    assert result["status"] == "success"
    assert result["render_workspace_id"] == "tea-dbgpa4on74is73d2vpk0"
    assert result["render_workspace_name"] == "Example Workspace"
    assert calls == ["whoami", "workspace_current"]


def test_render_missing_binary_fails_before_any_call(monkeypatch, tmp_path):
    calls = _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "render" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "RENDER_CLI_MISSING"
    assert result["exit_code"] == preflight.EXIT_MISCONFIG
    assert calls == []


def test_render_logged_out_fails_with_auth_code(monkeypatch, tmp_path):
    calls = _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.render,
        "whoami",
        lambda **k: {
            "status": "failed",
            "error_code": "RENDER_AUTH_FAILED",
            "exit_code": 1,
            "error_message": "failed to create client: run `render login` to authenticate",
            "retryable": False,
        },
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["checkpoint"] == "preflight"
    assert result["error_code"] == "RENDER_AUTH_FAILED"
    assert result["exit_code"] == preflight.EXIT_AUTH
    assert "render login" in result["error_message"]
    assert "workspace_current" not in calls


def test_render_workspace_failure_fails(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.render,
        "workspace_current",
        lambda **k: {
            "status": "failed",
            "error_code": "RENDER_CLI_ERROR",
            "exit_code": 0,
            "error_message": "render workspace current returned no workspace id",
            "retryable": False,
        },
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "RENDER_CLI_ERROR"
    assert result["exit_code"] == preflight.EXIT_MISCONFIG


def test_without_deploy_runs_no_render_checks(monkeypatch, tmp_path):
    calls = _all_good(monkeypatch, tmp_path)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "render" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(with_deploy=False)
    assert result["status"] == "success", result
    assert calls == []
    assert "render_workspace_id" not in result
