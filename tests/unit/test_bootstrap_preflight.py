"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.preflight` (U1 / R6 / SC4).

Preflight is pure validation with NO side effects: it checks that every CLI
login the run needs is present and usable *before* the orchestrator touches
any external system. A failure
must be structural (nothing was created), so the orchestrator routes it
through ``_fail(..., retryable=False)``.

These tests monkeypatch ``shutil.which`` / ``subprocess.run`` / env so no
real ``gh`` / ``railway`` binary is invoked.
"""

from __future__ import annotations

import inspect
import os

import pytest

from agentic_app_bootstrap.bootstrap import preflight


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ok_proc(returncode=0, stdout="", stderr=""):
    """A stand-in for ``subprocess.CompletedProcess``."""
    import subprocess

    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _all_good(monkeypatch, tmp_path):
    """Set up an environment where every preflight check passes. No Logto
    variable and no keystore exist: preflight needs neither."""
    monkeypatch.setattr(preflight.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(preflight.subprocess, "run", lambda *a, **k: _ok_proc(0))
    for name in ("LOGTO_M2M_APP_ID", "LOGTO_ENDPOINT", "PLATFORM_DOMAIN"):
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_preflight_takes_no_logto_or_keystore_argument():
    """Logto sign-in was removed: preflight checks CLI logins only."""
    params = set(inspect.signature(preflight.run_preflight).parameters)
    assert params == {
        "deploy_target", "with_deploy", "with_railway", "railway_workspace",
        "railway_project_known", "with_github", "timeout",
    }


def test_exported_logto_settings_are_ignored(monkeypatch, tmp_path):
    """A shell that still exports old Logto names changes nothing."""
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setenv("LOGTO_M2M_APP_ID", "old-admin-id")
    monkeypatch.setenv("PLATFORM_DOMAIN", "example.dev")
    assert preflight.run_preflight() == {"status": "success", "checkpoint": "preflight"}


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


# ---------------------------------------------------------------------------
# Binary presence
# ---------------------------------------------------------------------------


def test_missing_railway_binary_fails(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    # railway binary absent; everything else present
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "railway" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_RAILWAY_MISSING"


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


def test_missing_railway_binary_does_not_run_auth_check(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "railway" else f"/usr/bin/{name}",
    )

    def spy_run(argv, *a, **k):
        calls.append(argv)
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", spy_run)
    preflight.run_preflight()
    # railway whoami must never be shelled out when the binary is missing
    assert not any("railway" in (argv[0] if argv else "") for argv in calls)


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


def test_railway_logged_out_fails_with_auth_code(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)

    def run(argv, *a, **k):
        if argv[:1] == ["railway"]:
            return _ok_proc(1, stderr="Unauthorized. Please run railway login")
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", run)
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_RAILWAY_AUTH_FAILED"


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
# Env vars
# ---------------------------------------------------------------------------


def test_railway_needs_no_api_token(monkeypatch, tmp_path):
    """The `railway login` session is the only Railway credential."""
    _all_good(monkeypatch, tmp_path)
    for name in ("RAILWAY_API_TOKEN", "RAILWAY_TOKEN"):
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    result = preflight.run_preflight()
    assert result["status"] == "success"


def _whoami_json(monkeypatch, stdout, calls=None):
    """Fake subprocess: `railway whoami --json` prints ``stdout``."""

    def fake_run(argv, *a, **k):
        if calls is not None:
            calls.append(list(argv))
        if list(argv) == ["railway", "whoami", "--json"]:
            return _ok_proc(0, stdout=stdout)
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)


TWO_WORKSPACES = (
    '{"name": "n", "workspaces": '
    '[{"id": "w1", "name": "Alpha"}, {"id": "w2", "name": "Beta"}]}'
)


def test_several_railway_workspaces_without_flag_fails(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    _whoami_json(monkeypatch, TWO_WORKSPACES)
    result = preflight.run_preflight()
    assert result["status"] == "failed"
    assert result["error_code"] == "PREFLIGHT_RAILWAY_WORKSPACE_REQUIRED"
    assert result["exit_code"] == preflight.EXIT_MISCONFIG
    assert "--railway-workspace" in result["error_message"]
    assert "Alpha (w1), Beta (w2)" in result["error_message"]


def test_railway_workspace_flag_skips_the_workspace_lookup(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls: list[list[str]] = []
    _whoami_json(monkeypatch, TWO_WORKSPACES, calls)
    result = preflight.run_preflight(railway_workspace="Beta")
    assert result["status"] == "success"
    assert ["railway", "whoami", "--json"] not in calls


def test_blank_railway_workspace_counts_as_missing(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    _whoami_json(monkeypatch, TWO_WORKSPACES)
    result = preflight.run_preflight(railway_workspace="  ")
    assert result["error_code"] == "PREFLIGHT_RAILWAY_WORKSPACE_REQUIRED"


def test_one_railway_workspace_needs_no_flag(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    _whoami_json(monkeypatch, '{"workspaces": [{"id": "w1", "name": "Only"}]}')
    result = preflight.run_preflight()
    assert result["status"] == "success"


def test_known_railway_project_skips_the_workspace_lookup(monkeypatch, tmp_path):
    """A resume whose Railway project exists runs no `railway init`."""
    _all_good(monkeypatch, tmp_path)
    calls: list[list[str]] = []
    _whoami_json(monkeypatch, TWO_WORKSPACES, calls)
    result = preflight.run_preflight(railway_project_known=True)
    assert result["status"] == "success"
    assert ["railway", "whoami", "--json"] not in calls


def test_failed_workspace_lookup_does_not_block(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)

    def fake_run(argv, *a, **k):
        if list(argv) == ["railway", "whoami", "--json"]:
            return _ok_proc(1, stderr="boom")
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)
    assert preflight.run_preflight()["status"] == "success"


def test_railway_preflight_calls_drop_exported_tokens(monkeypatch, tmp_path):
    """An exported token would replace the `railway login` session."""
    _all_good(monkeypatch, tmp_path)
    monkeypatch.setenv("RAILWAY_TOKEN", "exported")
    monkeypatch.setenv("RAILWAY_API_TOKEN", "exported")
    envs: dict[str, dict] = {}

    def fake_run(argv, *a, **k):
        if argv and argv[0] == "railway":
            envs[" ".join(argv)] = k.get("env")
        return _ok_proc(0, stdout=TWO_WORKSPACES if "--json" in argv else "")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)
    preflight.run_preflight()
    assert set(envs) == {"railway whoami", "railway whoami --json"}
    for env in envs.values():
        assert env is not None
        assert "RAILWAY_TOKEN" not in env
        assert "RAILWAY_API_TOKEN" not in env
        assert env.get("HOME") == os.environ.get("HOME")


@pytest.mark.parametrize("stdout", ["", "not json", "[]", '{"workspaces": "x"}'])
def test_unreadable_workspace_list_does_not_block(monkeypatch, tmp_path, stdout):
    """Preflight is not stricter than `railway init`, which reports its own error."""
    _all_good(monkeypatch, tmp_path)
    _whoami_json(monkeypatch, stdout)
    result = preflight.run_preflight()
    assert result["status"] == "success"


# ---------------------------------------------------------------------------
# Flag-respect: skipped providers don't demand their creds
# ---------------------------------------------------------------------------


def test_no_railway_skips_railway_checks(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    # railway binary absent AND token absent — but with_railway=False so no fail
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "railway" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(with_railway=False)
    assert result["status"] == "success"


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
# Deploy target: Render (U4 / R5 / KTD2)
# ---------------------------------------------------------------------------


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


def test_render_target_passes_and_returns_workspace(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = _render_good(monkeypatch)
    result = preflight.run_preflight(deploy_target="render")
    assert result["status"] == "success"
    assert result["render_workspace_id"] == "tea-dbgpa4on74is73d2vpk0"
    assert result["render_workspace_name"] == "Example Workspace"
    assert calls == ["whoami", "workspace_current"]


def test_render_target_skips_railway_checks(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    _render_good(monkeypatch)
    seen = []

    def spy_run(argv, *a, **k):
        seen.append(argv)
        return _ok_proc(0)

    monkeypatch.setattr(preflight.subprocess, "run", spy_run)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "railway" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(deploy_target="render")
    assert result["status"] == "success", result
    assert not any(argv and argv[0] == "railway" for argv in seen)


def test_render_target_missing_binary_fails_before_any_call(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = _render_good(monkeypatch)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name == "render" else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(deploy_target="render")
    assert result["status"] == "failed"
    assert result["error_code"] == "RENDER_CLI_MISSING"
    assert result["exit_code"] == preflight.EXIT_MISCONFIG
    assert calls == []


def test_render_target_logged_out_fails_with_auth_code(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = _render_good(monkeypatch)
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
    result = preflight.run_preflight(deploy_target="render")
    assert result["status"] == "failed"
    assert result["checkpoint"] == "preflight"
    assert result["error_code"] == "RENDER_AUTH_FAILED"
    assert result["exit_code"] == preflight.EXIT_AUTH
    assert "render login" in result["error_message"]
    assert "workspace_current" not in calls


def test_render_target_workspace_failure_fails(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    _render_good(monkeypatch)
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
    result = preflight.run_preflight(deploy_target="render")
    assert result["status"] == "failed"
    assert result["error_code"] == "RENDER_CLI_ERROR"
    assert result["exit_code"] == preflight.EXIT_MISCONFIG


def test_render_target_without_deploy_runs_no_render_or_railway_checks(
    monkeypatch, tmp_path
):
    _all_good(monkeypatch, tmp_path)
    calls = _render_good(monkeypatch)
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda name: None if name in ("render", "railway") else f"/usr/bin/{name}",
    )
    result = preflight.run_preflight(
        deploy_target="render", with_deploy=False
    )
    assert result["status"] == "success", result
    assert calls == []
    assert "render_workspace_id" not in result


def test_railway_target_makes_no_render_call(monkeypatch, tmp_path):
    _all_good(monkeypatch, tmp_path)
    calls = _render_good(monkeypatch)
    which_seen = []

    def which(name):
        which_seen.append(name)
        return f"/usr/bin/{name}"

    monkeypatch.setattr(preflight.shutil, "which", which)
    result = preflight.run_preflight()
    assert result["status"] == "success"
    assert calls == []
    assert "render" not in which_seen
    assert "railway" in which_seen
    assert "render_workspace_id" not in result
