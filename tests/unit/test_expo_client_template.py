"""The Expo client in a rendered app: its shape and the rules jest cannot see.

The generated app's own jest suite checks the client code. These tests run in
this repo's CI, which does not install the client, so they check the files
Copier writes: the folder layout, the empty kit folder, the token-only colors,
the workspace entry, and that the web session code never sends a bearer
header or writes auth state to browser storage.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from copier import run_copy

REPO_ROOT = Path(__file__).parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "templates" / "mini-app"


def _render(dst: Path, **overrides) -> Path:
    data = {
        "app_name": "demo-app",
        "app_description": "A demo app",
        "github_user": "testuser",
        "auth_provider": "google",
        "deploy_target": "render",
        "file_config": True,
        "include_frontend": True,
        "frontend_framework": "expo",
        **overrides,
    }
    run_copy(
        src_path=str(TEMPLATE_DIR),
        dst_path=str(dst),
        data=data,
        defaults=True,
        unsafe=True,
        skip_tasks=True,
        quiet=True,
        overwrite=True,
    )
    return dst / data["app_name"]


@pytest.fixture(scope="module")
def expo_app(tmp_path_factory) -> Path:
    return _render(tmp_path_factory.mktemp("expo"))


@pytest.fixture(scope="module")
def backend_app(tmp_path_factory) -> Path:
    """A Google app with no frontend: the one shape without the Expo client."""
    return _render(tmp_path_factory.mktemp("backend"), include_frontend=False)


def test_copier_refuses_expo_with_logto(tmp_path):
    """The CLI refuses Logto; a direct `copier copy` must refuse it too."""
    with pytest.raises(ValueError, match="no longer has Logto sign-in"):
        _render(tmp_path, auth_provider="logto")
    assert not (tmp_path / "demo-app" / "client").exists()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"with_db": False}, "expo frontend needs a database"),
        ({"variant": "static-dashboard"}, "no longer has the static-dashboard variant"),
    ],
)
def test_copier_refuses_expo_without_backend_or_database(tmp_path, overrides, message):
    with pytest.raises(ValueError, match=message):
        _render(tmp_path, **overrides)
    assert not (tmp_path / "demo-app" / "client").exists()


def test_no_frontend_without_database_still_renders(tmp_path):
    app = _render(tmp_path, include_frontend=False, with_db=False)
    assert not (app / "client").exists()
    assert not (app / "app" / "db").exists()


def _client_sources(app: Path) -> list[Path]:
    return sorted(
        path
        for path in (app / "client").rglob("*")
        if path.is_file() and path.suffix in {".ts", ".tsx", ".js", ".mjs", ".css"}
    )


def test_expo_app_has_client_and_no_vite_frontend(expo_app):
    assert (expo_app / "client" / "src" / "app" / "_layout.tsx").is_file()
    assert (expo_app / "client" / "src" / "app" / "(app)" / "_layout.tsx").is_file()
    assert not (expo_app / "frontend").exists()


def test_backend_app_has_no_client(backend_app):
    assert not (backend_app / "client").exists()
    assert not (backend_app / "frontend").exists()


def test_no_jinja_syntax_left_in_client_files(expo_app):
    """Copier renders only `.jinja` files; a `{{` left in a plain file is a bug."""
    leftover = re.compile(r"\{%|\{\{\s*(app_name|mobile_app_id|\")")
    offenders = [
        str(path.relative_to(expo_app))
        for path in _client_sources(expo_app)
        if leftover.search(path.read_text())
    ]
    assert offenders == []


def test_workspace_lists_the_client(expo_app):
    workspace = (expo_app / "pnpm-workspace.yaml").read_text()
    assert "  - client\n" in workspace
    assert "  - frontend\n" not in workspace


def test_component_kit_folder_ships_empty(expo_app):
    """Theme recipes install their kit into `client/src/components/ui/` (KTD19)."""
    kit = expo_app / "client" / "src" / "components" / "ui"
    assert sorted(path.name for path in kit.iterdir()) == [".gitkeep"]


def test_host_contract_paths_exist(expo_app):
    """Paths the theme recipes depend on (KTD19)."""
    client = expo_app / "client"
    for rel in (
        "src/lib/utils.ts",
        "src/session/index.ts",
        "src/design/tokens.ts",
        "src/design/appearance.tsx",
        "src/app/index.tsx",
        "src/app/login.tsx",
        "src/app/(app)/home.tsx",
    ):
        assert (client / rel).is_file(), rel
    tsconfig = json.loads((client / "tsconfig.json").read_text())
    assert tsconfig["compilerOptions"]["paths"] == {"@/*": ["./src/*"]}
    assert "baseUrl" not in tsconfig["compilerOptions"]
    scripts = json.loads((client / "package.json").read_text())["scripts"]
    assert {"typecheck", "test", "export:web"} <= scripts.keys()


def test_every_jest_project_loads_the_shared_setup(expo_app):
    """Jest does not copy top-level keys into `projects`.

    With `"preset": "jest-expo/universal"`, a top-level `setupFiles` never ran,
    so the async-storage mock in tests/setup.ts was missing on every platform.
    """
    jest = json.loads((expo_app / "client" / "package.json").read_text())["jest"]
    assert "setupFiles" not in jest and "preset" not in jest
    presets = [project["preset"] for project in jest["projects"]]
    assert presets == [f"jest-expo/{name}" for name in ("ios", "android", "web", "node")]
    for project in jest["projects"]:
        assert project["setupFiles"] == ["./tests/setup.ts"], project["preset"]


def test_hex_colors_live_only_in_token_files(expo_app):
    client = expo_app / "client"
    allowed = re.compile(r"^src/design/tokens\.ts$|^src/themes/[^/]+/tokens\.ts$")
    offenders = [
        str(path.relative_to(client))
        for path in _client_sources(expo_app)
        if not allowed.match(str(path.relative_to(client)))
        and "tests" not in path.relative_to(client).parts
        and re.search(r"#[0-9a-fA-F]{3,8}\b", path.read_text())
    ]
    assert offenders == []


def test_web_session_uses_the_cookie_only(expo_app):
    """Security boundary: the browser never holds a bearer credential."""
    web = (expo_app / "client" / "src" / "session" / "provider.web.tsx").read_text()
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "", web, flags=re.S)
    assert "Authorization" not in code
    assert "localStorage" not in code
    assert "sessionStorage" not in code
    assert 'credentials: "same-origin"' in code


def test_native_credential_lives_only_in_the_secure_store(expo_app):
    session = expo_app / "client" / "src" / "session"
    store = (session / "native-store.ts").read_text()
    assert "WHEN_UNLOCKED_THIS_DEVICE_ONLY" in store
    for path in session.iterdir():
        code = path.read_text()
        assert "AsyncStorage" not in code, path.name
        assert "console." not in code, path.name


def test_web_writes_only_the_appearance_key(expo_app):
    client = expo_app / "client"
    writers = {
        str(path.relative_to(client))
        for path in _client_sources(expo_app)
        if "tests" not in path.relative_to(client).parts
        and re.search(r"localStorage\.setItem|sessionStorage\.", path.read_text())
    }
    assert writers == {"src/design/appearance-store.web.ts"}


def _client_scheme_pattern(app: Path) -> str:
    flow = (app / "client" / "src" / "session" / "native-flow.ts").read_text()
    return re.search(r"SCHEME_PATTERN = /\^(.+)\$/;", flow).group(1)


@pytest.mark.parametrize("app_name", ["my-app", "myapp", "a1", "x-2-y"])
def test_generated_scheme_passes_the_client_check(tmp_path, app_name):
    """The client refuses a scheme it cannot use; every app name Copier accepts must pass."""
    app = _render(tmp_path, app_name=app_name)
    scheme = json.loads((app / "client" / "app.json").read_text())["expo"]["scheme"]
    assert re.fullmatch(_client_scheme_pattern(app), scheme), scheme


def test_android_blocks_permissions_the_app_does_not_use(expo_app):
    """Libraries add these; the app needs none. A Gradle release merge confirmed removal."""
    android = json.loads((expo_app / "client" / "app.json").read_text())["expo"]["android"]
    assert set(android["blockedPermissions"]) == {
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
        "android.permission.SYSTEM_ALERT_WINDOW",
        "android.permission.USE_BIOMETRIC",
        "android.permission.USE_FINGERPRINT",
    }
    native = expo_app / "client" / "src"
    assert not any(
        "requireAuthentication" in path.read_text()
        for path in native.rglob("*.ts*")
    ), "biometric unlock is in use: unblock USE_BIOMETRIC and USE_FINGERPRINT"


def test_client_scheme_check_accepts_digit_leading_parts(expo_app):
    """A later scheme part may start with a digit (URI scheme rule).

    New slugs start with a letter, but an app ID edited by hand may not.
    """
    assert re.fullmatch(_client_scheme_pattern(expo_app), "com.example.123-notes")


@pytest.mark.parametrize(("fixture", "head"), [("expo_app", "004"), ("backend_app", "002")])
def test_migrations_have_one_head(request, fixture, head):
    """Migrations 003 (native sign-in) and 004 (customer subject kind) render only for Expo.

    003 chains to 002, and 004 chains to 003.

    This repo does not install Alembic, so the IDs are read from the files.
    The generated Expo app also checks this with Alembic itself.
    """
    app = request.getfixturevalue(fixture)
    revisions, parents = set(), set()
    for path in (app / "app" / "db" / "migrations" / "versions").glob("*.py"):
        text = path.read_text()
        revisions.add(re.search(r'^revision: str = "(\w+)"', text, re.M).group(1))
        parent = re.search(r'^down_revision: str \| None = (?:"(\w+)"|None)', text, re.M)
        if parent.group(1):
            parents.add(parent.group(1))
    assert sorted(revisions - parents) == [head]


def test_only_expo_apps_have_the_mobile_telemetry_label(expo_app, backend_app):
    """The phone app's requests carry `mobile`; an app with no client keeps #38's four labels."""
    expo_telemetry = (expo_app / "app/telemetry.py").read_text()
    assert 'CallerKind = Literal["web", "cli", "mcp", "mobile", "unknown"]' in expo_telemetry
    native_auth = (expo_app / "app/auth/mobile.py").read_text()
    assert re.search(
        r'telemetry\.publish_authenticated_actor\(\s*session\.actor, "mobile",'
        r'\s*email=session\.email, subject_kind=session\.subject_kind,',
        native_auth,
    )
    assert not (backend_app / "app/auth/mobile.py").exists()
    backend_telemetry = (backend_app / "app/telemetry.py").read_text()
    assert 'CallerKind = Literal["web", "cli", "mcp", "unknown"]' in backend_telemetry
    assert "mobile" not in backend_telemetry


def test_no_lucide_barrel_import(expo_app):
    offenders = [
        str(path.relative_to(expo_app))
        for path in _client_sources(expo_app)
        if re.search(r"""from\s+["']lucide-react-native["']""", path.read_text())
    ]
    assert offenders == []


def test_docker_image_builds_and_serves_the_web_export(expo_app):
    dockerfile = (expo_app / "Dockerfile").read_text()
    assert "COPY client/package.json client/" in dockerfile
    assert "RUN cd client && pnpm run export:web" in dockerfile
    assert "COPY --from=frontend-build /build/client/dist client/dist" in dockerfile
    assert "frontend/" not in dockerfile
    # The served path matches what the backend reads.
    assert 'DIST = Path("client/dist")' in (expo_app / "app" / "web_client.py").read_text()

    ignored = (expo_app / ".dockerignore").read_text().splitlines()
    for entry in (
        "**/node_modules",
        "**/dist",
        ".env",
        "client/ios",
        "client/android",
        "**/.env",
        "**/.env.*",
    ):
        assert entry in ignored
    # The last matching rule wins: the nested env rules come before the example exception.
    assert ignored.index("**/.env.*") < ignored.index("!**/.env.example")


def test_client_env_example_holds_only_public_settings(expo_app):
    """EXPO_PUBLIC_* values are copied into the bundle, so the example holds no secret."""
    lines = (expo_app / "client" / ".env.example").read_text().splitlines()
    names = [line.split("=", 1)[0] for line in lines if line and not line.startswith("#")]
    assert names == ["EXPO_PUBLIC_API_URL", "EXPO_PUBLIC_ALLOW_LOCAL_HTTP"]
    sources = "\n".join(path.read_text() for path in _client_sources(expo_app))
    used = set(re.findall(r"process\.env\.(EXPO_PUBLIC_\w+)", sources))
    assert used == set(names)


def test_ci_runs_client_checks_and_accessibility_tests(expo_app):
    import yaml

    workflow = yaml.safe_load((expo_app / ".github" / "workflows" / "ci.yml").read_text())
    assert set(workflow["jobs"]) == {"backend", "client"}
    steps = workflow["jobs"]["client"]["steps"]
    runs = [step.get("run") for step in steps]
    for command in (
        "pnpm test",
        "npx tsc --noEmit",
        "pnpm run lint",
        "pnpm run export:web",
        "pnpm exec playwright install --with-deps chromium",
        "pnpm run test:a11y",
    ):
        assert command in runs
    assert all(step.get("working-directory") in (None, "client") for step in steps)
    # The accessibility tests run against the export, so the export comes first.
    assert runs.index("pnpm run export:web") < runs.index("pnpm run test:a11y")


def test_package_scripts_reach_the_client(expo_app):
    root = json.loads((expo_app / "package.json").read_text())
    client = json.loads((expo_app / "client" / "package.json").read_text())
    names = ("web", "test:client", "typecheck:client", "lint:client", "export:web", "test:a11y")
    for name in names:
        assert root["scripts"][name].startswith("pnpm --filter client ")
        assert root["scripts"][name].split()[-1] in client["scripts"]


def test_playwright_files_stay_out_of_jest(expo_app):
    """Jest picks up `*.spec.*` and `*.test.*`; Playwright files end in `.e2e.ts`."""
    e2e = sorted(path.name for path in (expo_app / "client" / "e2e").iterdir())
    assert e2e == ["a11y.e2e.ts", "serve-dist.mjs"]
    assert 'testMatch: "**/*.e2e.ts"' in (expo_app / "client" / "playwright.config.ts").read_text()
