"""End-to-end test: a generated Google-auth app through its CLI and MCP server.

Renders the template with ``auth_provider=google``, installs the app in its
own venv, and starts the real API with uvicorn on localhost (SQLite file DB,
dummy Google settings). Most agent keys come from the app's own operator
tool, ``python -m app.auth.agent_keys new``. The test then drives the
installed ``<slug>`` CLI and the ``<slug>-mcp`` stdio server against that API.
One test gets its key with ``<slug> login`` instead and approves the login
with a session cookie that it signs with the test ``SESSION_SECRET``.

Nothing leaves the machine: no Google call (no browser sign-in happens), no
cloud resource, no real secret. ``HOME`` points at a temp dir so nothing from the
operator's home directory reaches the app.

The machine-auth contract under test is
``docs/agent-auth-contract.md``.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import anyio
import httpx
import pytest
from itsdangerous import TimestampSigner

from agentic_app_bootstrap.bootstrap import template as template_mod

pytestmark = pytest.mark.slow

REPO_ROOT = Path(__file__).parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "templates" / "mini-app"
APP = "gauth-app"
APP_UPPER = "GAUTH_APP"
OWNER = "google:1234"
OTHER_USER = "google:5678"
OWNER_EMAIL = "owner@example.com"
SESSION_SECRET = "s" * 48  # A dummy value for this test only.
USER_CODE_RE = re.compile(r"^Enter this code: (\S+)$")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def app_env(tmp_path_factory):
    """Render, install, create keys, and start the API. Yields shared state."""
    root = tmp_path_factory.mktemp("google-e2e")
    template_mod.render_template(
        template_dir=TEMPLATE_DIR,
        output_dir=root,
        data={
            "app_name": APP,
            "app_description": "Google CLI and MCP end-to-end",
            "include_frontend": False,
            "github_user": "testuser",
            "deploy_target": "render",
            "auth_provider": "google",
            "file_config": True,
        },
        variant="full",
    )
    app_dir = root / APP
    assert (app_dir / "app/mcp_server/server.py").is_file()

    venv = app_dir / ".venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=60)
    pip = subprocess.run(
        [str(venv / "bin/pip"), "install", "-q", "-e", ".[dev]"],
        cwd=app_dir, capture_output=True, text=True, timeout=600,
    )
    assert pip.returncode == 0, pip.stderr[-2000:]

    home = root / "home"
    home.mkdir()
    keys_dir = root / "keys"
    keys_dir.mkdir()
    base_env = {"PATH": os.environ["PATH"], "HOME": str(home)}

    def new_key(key_id: str, actor: str, write: bool) -> tuple[Path, dict]:
        out = keys_dir / f"{key_id}.agent-key"
        argv = [
            str(venv / "bin/python"), "-m", "app.auth.agent_keys", "new",
            "--id", key_id, "--actor", actor, "--out", str(out),
        ] + (["--write"] if write else [])
        proc = subprocess.run(
            argv, cwd=app_dir, env=base_env, capture_output=True, text=True, timeout=60
        )
        assert proc.returncode == 0, proc.stderr
        result = json.loads(proc.stdout)
        # The operator tool must never print the key itself.
        assert out.read_text().strip() not in proc.stdout
        return out, result["entry"]

    keys = {
        "rw": new_key("owner-rw", OWNER, write=True),
        "ro": new_key("owner-ro", OWNER, write=False),
        "other": new_key("other-rw", OTHER_USER, write=True),
    }

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    (app_dir / "config/app.toml").write_text(
        "[app]\nauto_create_tables = true\n[auth]\n"
        f'auth_allowed_emails = "{OWNER_EMAIL}"\napp_base_url = "{base_url}"\n'
    )
    server_env = {
        **base_env,
        "DATABASE_URL": f"sqlite+aiosqlite:///{root / 'e2e.db'}",
        "GOOGLE_CLIENT_ID": "test-client.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET": "test-secret",
        "SESSION_SECRET": SESSION_SECRET,
        "AGENT_CREDENTIALS": json.dumps([entry for _, entry in keys.values()]),
    }
    server = subprocess.Popen(
        [str(venv / "bin/uvicorn"), "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=app_dir, env=server_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{base_url}/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if server.poll() is not None or time.monotonic() > deadline:
                server.kill()
                pytest.fail(f"API did not start:\n{server.stdout.read()[-3000:]}")
            time.sleep(0.2)

        yield {
            "app_dir": app_dir,
            "venv": venv,
            "base_env": base_env,
            "base_url": base_url,
            "keys": keys,
        }
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


def client_env(state, key: str, actor: str = OWNER, **extra) -> dict[str, str]:
    key_file, _ = state["keys"][key]
    return {
        **state["base_env"],
        f"{APP_UPPER}_API_URL": state["base_url"],
        f"{APP_UPPER}_USER_SUB": actor,
        f"{APP_UPPER}_AGENT_KEY_FILE": str(key_file),
        **extra,
    }


def cli(state, env, *args) -> tuple[int, dict]:
    proc = subprocess.run(
        [str(state["venv"] / "bin" / APP), "--json", *args],
        cwd=state["app_dir"], env=env, capture_output=True, text=True, timeout=60,
    )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, f"stdout must be one JSON line: {proc.stdout!r} {proc.stderr!r}"
    return proc.returncode, json.loads(lines[0])


async def mcp_call(state, env, tool: str, args: dict):
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(
        command=str(state["venv"] / "bin" / f"{APP}-mcp"), args=[], env=env
    )
    async with Client(params) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        return names, await c.call_tool(tool, args)


def test_owner_updates_with_cli_and_reads_with_mcp(app_env):
    code, mine = cli(
        app_env, client_env(app_env, "rw"), "me", "update", "--timezone", "Europe/Paris"
    )
    assert code == 0, json.dumps(mine)
    assert (mine["user_id"], mine["timezone"]) == (OWNER, "Europe/Paris")
    names, result = anyio.run(mcp_call, app_env, client_env(app_env, "rw"), "me_get", {})
    assert names == {"me_get"}
    assert not result.is_error, result.content
    assert result.structured_content["user_id"] == OWNER
    assert result.structured_content["timezone"] == "Europe/Paris"


def test_mcp_write_with_read_write_key_and_opt_in(app_env):
    env = client_env(app_env, "rw", **{f"{APP_UPPER}_MCP_ALLOW_WRITES": "true"})
    names, changed = anyio.run(mcp_call, app_env, env, "me_update", {"timezone": "Asia/Tokyo"})
    assert names == {"me_get", "me_update"}
    assert not changed.is_error, changed.content
    code, fetched = cli(app_env, client_env(app_env, "rw"), "me", "show")
    assert code == 0, json.dumps(fetched)
    assert fetched["timezone"] == "Asia/Tokyo"


def test_read_only_key_cannot_write(app_env):
    code, out = cli(app_env, client_env(app_env, "ro"), "me", "update", "--timezone", "UTC")
    assert code == 3
    assert out["error_code"] == "missing_scope"
    code, out = cli(app_env, client_env(app_env, "ro"), "me")
    assert code == 0, json.dumps(out)
    assert out["user_id"] == OWNER


def test_server_enforces_scope_even_when_mcp_writes_are_on(app_env):
    env = client_env(app_env, "ro", **{f"{APP_UPPER}_MCP_ALLOW_WRITES": "true"})
    names, result = anyio.run(mcp_call, app_env, env, "me_update", {"timezone": "UTC"})
    assert "me_update" in names
    assert result.is_error
    assert "missing_scope" in result.content[0].text


def test_key_bound_to_another_actor_is_refused(app_env):
    code, out = cli(app_env, client_env(app_env, "other", actor=OWNER), "me")
    assert code == 3
    assert out["error_code"] == "actor_mismatch"


def test_users_see_only_their_own_profile(app_env):
    code, mine = cli(
        app_env, client_env(app_env, "rw"), "me", "update", "--timezone", "Europe/Berlin"
    )
    assert code == 0, json.dumps(mine)
    code, theirs = cli(app_env, client_env(app_env, "other", actor=OTHER_USER), "me")
    assert code == 0, json.dumps(theirs)
    assert theirs["user_id"] == OTHER_USER
    assert theirs["timezone"] != "Europe/Berlin"


def test_wrong_secret_is_rejected(app_env, tmp_path):
    key_file, _ = app_env["keys"]["rw"]
    forged = tmp_path / "forged.agent-key"
    key_id = key_file.read_text().strip().split(".")[1]
    forged.write_text(f"agk.{key_id}." + "Z" * 43)
    forged.chmod(0o600)
    env = client_env(app_env, "rw", **{f"{APP_UPPER}_AGENT_KEY_FILE": str(forged)})
    code, out = cli(app_env, env, "me")
    assert code == 2
    assert out["error_code"] == "invalid_agent_credential"


def test_google_token_is_not_a_machine_credential(app_env):
    jwt_like = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl"
    env = client_env(app_env, "rw")
    del env[f"{APP_UPPER}_AGENT_KEY_FILE"]
    env[f"{APP_UPPER}_AGENT_KEY"] = jwt_like
    code, out = cli(app_env, env, "me")
    assert code == 5
    assert out["error_code"] == "misconfigured"
    assert jwt_like not in out["error_message"]


def test_bearer_jwt_sent_directly_is_rejected_by_the_server(app_env):
    resp = httpx.get(
        f"{app_env['base_url']}/api/me",
        headers={
            "Authorization": "Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2ln",
            f"X-{APP_UPPER}-Actor-Sub": OWNER,
        },
        timeout=5,
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "invalid_agent_credential"


# ---------------------------------------------------------------------------
# `<slug> login`: the browser approval, then every command with no key env var
# ---------------------------------------------------------------------------


def session_cookie(user_id: str, email: str, csrf: str) -> str:
    """A `session` cookie as Starlette's SessionMiddleware writes it.

    The value is the session dict as JSON in base64, signed with the server's
    SESSION_SECRET. The keys are the ones in app/auth/middleware.py.
    """
    data = {"uid": user_id, "email": email, "auth_at": int(time.time()), "csrf": csrf}
    payload = base64.b64encode(json.dumps(data).encode("utf-8"))
    return TimestampSigner(SESSION_SECRET).sign(payload).decode("utf-8")


def approve_in_browser(base_url: str, user_code: str, *, write: bool) -> None:
    """Do what the person does on /auth/cli/approve: look up the code, then approve."""
    csrf = secrets.token_urlsafe(16)
    headers = {
        "Cookie": f"session={session_cookie(OWNER, OWNER_EMAIL, csrf)}",
        "Origin": base_url,
        "Sec-Fetch-Site": "same-origin",
    }
    with httpx.Client(base_url=base_url, headers=headers, timeout=10) as browser:
        page = browser.get("/auth/cli/approve")
        assert page.status_code == 200, page.text
        assert 'name="user_code" value=""' in page.text

        found = browser.post(
            "/auth/cli/approve",
            data={"action": "lookup", "user_code": user_code, "csrf_token": csrf},
        )
        assert found.status_code == 200, found.text
        assert "Reported by the device, not verified" in found.text
        assert 'name="write"' in found.text  # The CLI asked for write.

        form = {"action": "approve", "user_code": user_code, "csrf_token": csrf}
        if write:
            form["write"] = "1"
        approved = browser.post("/auth/cli/approve", data=form)
        assert approved.status_code == 200, approved.text
        assert "<h1>Approved</h1>" in approved.text


def test_login_in_the_browser_then_cli_and_mcp_work_with_no_key_env(app_env, tmp_path):
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    # Only these three: no API URL, user, or key setting.
    env = {**app_env["base_env"], "XDG_CONFIG_HOME": str(xdg)}
    assert set(env) == {"PATH", "HOME", "XDG_CONFIG_HOME"}
    base_url = app_env["base_url"]

    login = subprocess.Popen(
        [str(app_env["venv"] / "bin" / APP), "--json", "login", "--no-browser", "--write",
         "--api-url", base_url],
        cwd=app_env["app_dir"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )
    try:
        seen = []
        user_code = None
        # Each line comes at once, or the CLI ends and readline returns "".
        for line in iter(login.stderr.readline, ""):
            seen.append(line)
            match = USER_CODE_RE.match(line.rstrip("\n"))
            if match:
                user_code = match.group(1)
                break
        assert user_code is not None, "".join(seen)

        approve_in_browser(base_url, user_code, write=True)

        # The first poll waits 1.2 times the 5-second interval.
        stdout, stderr = login.communicate(timeout=60)
    finally:
        if login.poll() is None:
            login.kill()
            login.communicate()
    stderr = "".join(seen) + stderr
    assert login.returncode == 0, stderr
    result = json.loads(stdout)
    assert result["user_sub"] == OWNER
    assert sorted(result["scopes"]) == ["read", "write"]
    key_id = result["key_id"]
    assert key_id.startswith("cli-")

    config_dir = xdg / APP
    key_file = config_dir / f"{key_id}.agent-key"
    assert (config_dir / "config.toml").stat().st_mode & 0o777 == 0o600
    assert key_file.stat().st_mode & 0o777 == 0o600
    key = key_file.read_text().strip()
    assert key.startswith(f"agk.{key_id}.")
    assert key not in stdout and key not in stderr

    code, mine = cli(app_env, env, "me", "update", "--timezone", "America/Chicago")
    assert code == 0, json.dumps(mine)
    assert mine["user_id"] == OWNER

    code, listed = cli(app_env, env, "keys", "list")
    assert code == 0, json.dumps(listed)
    by_id = {k["key_id"]: k for k in listed["keys"]}
    assert by_id[key_id]["created_via"] == "cli-login"
    assert sorted(by_id[key_id]["scopes"]) == ["read", "write"]
    # The owner's AGENT_CREDENTIALS keys show as read-only rows.
    assert by_id["owner-rw"]["created_via"] == "env"

    names, result = anyio.run(mcp_call, app_env, env, "me_get", {})
    assert "me_get" in names
    assert not result.is_error, result.content
    assert result.structured_content["timezone"] == "America/Chicago"

    code, out = cli(app_env, env, "logout")
    assert code == 0, json.dumps(out)
    assert out == {"key_id": key_id, "server": "revoked"}
    assert not key_file.exists()

    code, out = cli(app_env, env, "me")
    assert code == 5, json.dumps(out)
    assert out["error_code"] == "misconfigured"
    assert "login" in out["error_message"]

    # The server revoked the key, so a copy of it no longer works.
    resp = httpx.get(
        f"{base_url}/api/me",
        headers={"Authorization": f"Bearer {key}", f"X-{APP_UPPER}-Actor-Sub": OWNER},
        timeout=5,
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "agent_credential_revoked"
