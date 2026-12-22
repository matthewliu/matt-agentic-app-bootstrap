"""Tests for the per-app CLI subpackage scaffolded by Copier (Task #11, Track B).

Both variants (`full` and `lightweight-api`) render `app/cli/`.

Per R16, generated files mirror `agentic_app_bootstrap/output.py` and
`agentic_app_bootstrap/agent_context.py`; the mirror header comment must be present so
maintainers know to update both sides until v2 extracts a shared package.

The CLI uses an agent key. The Logto token cache and its `filelock` guard
(PERF-005) were removed with Logto sign-in.

These tests use the in-process Copier wrapper (`render_template`) added in
Task #6 so render is sub-second.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agentic_app_bootstrap.bootstrap import template as template_mod


REPO_ROOT = Path(__file__).parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "templates" / "mini-app"


def _render(
    tmp_path: Path,
    *,
    variant: str = "full",
    app_name: str = "demo-app",
    include_frontend: bool = False,
    deploy_target: str = "railway",
) -> Path:
    """Render the template and return the path to the rendered app dir."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    template_mod.render_template(
        template_dir=TEMPLATE_DIR,
        output_dir=out,
        data={
            "app_name": app_name,
            "app_description": "smoke",
            "include_frontend": include_frontend,
            "github_user": "testuser",
            "auth_provider": "google",
            "deploy_target": deploy_target,
        },
        variant=variant,
    )
    return out / app_name


class TestVariantMatrix:
    """`app/cli/` ships with every variant."""

    def test_full_variant_renders_cli(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert (rendered / "app" / "cli" / "main.py").exists(), (
            "full variant must render app/cli/main.py"
        )

    def test_lightweight_api_variant_renders_cli(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert (rendered / "app" / "cli" / "main.py").exists(), (
            "lightweight-api variant must render app/cli/main.py"
        )


class TestCliFilesPresent:
    """All required files in the app/cli/ subpackage are rendered."""

    @pytest.fixture
    def cli_dir(self, tmp_path: Path) -> Path:
        rendered = _render(tmp_path, variant="full")
        return rendered / "app" / "cli"

    @pytest.mark.parametrize(
        "relpath",
        [
            "__init__.py",
            "main.py",
            "client.py",
            "output.py",
            "agent_context.py",
            "commands/__init__.py",
            "commands/example.py",
        ],
    )
    def test_file_exists(self, cli_dir: Path, relpath: str):
        path = cli_dir / relpath
        assert path.exists(), f"expected {path} to exist after render"


class TestMirrorHeaders:
    """R16: output.py and agent_context.py carry mirror-comment headers."""

    def test_output_has_mirror_header(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        first_line = (rendered / "app" / "cli" / "output.py").read_text().splitlines()[0]
        assert "Mirror of agentic_app_bootstrap/output.py" in first_line, (
            f"output.py first line must contain R16 mirror notice; got: {first_line!r}"
        )

    def test_agent_context_has_mirror_header(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        first_line = (
            rendered / "app" / "cli" / "agent_context.py"
        ).read_text().splitlines()[0]
        assert "Mirror of agentic_app_bootstrap/agent_context.py" in first_line, (
            f"agent_context.py first line must contain R16 mirror notice; got: {first_line!r}"
        )


class TestClientCredential:
    """The CLI sends an agent key. The Logto token cache is gone."""

    def test_client_has_no_logto_token_cache(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full", app_name="foo-app")
        content = (rendered / "app" / "cli" / "client.py").read_text()
        assert "filelock" not in content and "FileLock" not in content
        assert ".cache/foo-app" not in content
        assert "Logto" not in content.replace("Logto sign-in was removed", "")

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes only")
    def test_client_refuses_a_key_file_others_can_read(self, tmp_path: Path):
        # We don't run the CLI here; the generated test_cli_login_client.py
        # does. Assert the mode check exists so reviewers can find it.
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "app" / "cli" / "client.py").read_text()
        assert "& 0o077" in content, (
            "client.py must refuse a key file that group or others can read"
        )


class TestCliCompiles:
    """The rendered Python is syntactically valid."""

    @pytest.mark.parametrize(
        "relpath",
        [
            "__init__.py",
            "main.py",
            "client.py",
            "output.py",
            "agent_context.py",
            "commands/__init__.py",
            "commands/example.py",
        ],
    )
    def test_compile(self, tmp_path: Path, relpath: str):
        import py_compile

        rendered = _render(tmp_path, variant="full")
        path = rendered / "app" / "cli" / relpath
        # py_compile raises PyCompileError on syntax errors — surfaces stack.
        py_compile.compile(str(path), doraise=True)


class TestAgentContextDeployTarget:
    """agent_context.py names the host the app deploys to (render-deploy-target U3)."""

    def test_render_target_names_render(self, tmp_path: Path):
        import py_compile

        rendered = _render(tmp_path, variant="full", deploy_target="render")
        path = rendered / "app" / "cli" / "agent_context.py"
        content = path.read_text()
        assert "Railway" not in content
        assert "Render service name" in content
        py_compile.compile(str(path), doraise=True)

    def test_railway_target_names_railway(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full", deploy_target="railway")
        content = (rendered / "app" / "cli" / "agent_context.py").read_text()
        assert "Railway project name" in content
        assert "Render" not in content


class TestExampleCommandShape:
    """commands/example.py demonstrates the agent key → API → output flow."""

    def test_example_uses_get_client(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "app" / "cli" / "commands" / "example.py").read_text()
        # Must call get_client() (agent key + API call abstraction) and
        # render output via the output module so the --json contract holds.
        assert "get_client" in content, (
            "example.py must call get_client() to make the API call"
        )

    def test_example_supports_json_flag(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "app" / "cli" / "commands" / "example.py").read_text()
        assert "--json" in content or "json_output" in content, (
            "example.py must expose --json flag for machine-readable output"
        )
