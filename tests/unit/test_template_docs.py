"""Track B Task #14: rendered AGENT_CONTEXT.md + README "Per-App Token Isolation" section.

Per spec §B5 the generated app ships two documentation surfaces that an agent
or human can read to onboard quickly:

1. ``AGENT_CONTEXT.md`` — a one-page primer that points at the authoritative
   ``<app> agent-context --json`` introspection. It documents the identity
   model (agent key + ``X-<App>-Actor-Sub`` header), the optional env vars,
   and the 0-5 exit-code contract from §B2.

2. ``README.md`` gains a "Per-App Token Isolation" section that lists all
   eight invariants from spec §Track C / docs/SECURITY.md. The literal
   "Invariant 1" through "Invariant 8" labels must appear so reviewers and
   grep-based audits can map README content back to the canonical spec.

Every variant has a CLI, so every variant renders ``AGENT_CONTEXT.md`` and
the README section.

Tests use the in-process Copier wrapper (``render_template``) for sub-second
render times.
"""

from __future__ import annotations

import re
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
            "deploy_target": deploy_target,
            "auth_provider": "google",
            # Every frontend is the Expo app.
            **({"frontend_framework": "expo"} if include_frontend else {}),
        },
        variant=variant,
    )
    return out / app_name


# ---------------------------------------------------------------------------
# AGENT_CONTEXT.md presence / absence per R10 variant matrix.
# ---------------------------------------------------------------------------


class TestAgentContextPresence:
    """``AGENT_CONTEXT.md`` ships whenever a per-app CLI does (R10)."""

    def test_full_variant_has_agent_context(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert (rendered / "AGENT_CONTEXT.md").exists(), (
            "full variant must render AGENT_CONTEXT.md"
        )

    def test_lightweight_api_variant_has_agent_context(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert (rendered / "AGENT_CONTEXT.md").exists(), (
            "lightweight-api variant must render AGENT_CONTEXT.md"
        )


# ---------------------------------------------------------------------------
# AGENT_CONTEXT.md content — must point at the slug-substituted CLI introspection.
# ---------------------------------------------------------------------------


class TestAgentContextContent:
    """AGENT_CONTEXT.md is an agent-facing primer pointing at the JSON contract."""

    def test_mentions_agent_context_json_with_slug(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full", app_name="foo")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        # Spec §B5: AGENT_CONTEXT.md "points at <app> agent-context --json
        # as the authoritative reference". Slug substitution must be live.
        assert "foo agent-context --json" in content, (
            "AGENT_CONTEXT.md must reference '<slug> agent-context --json' "
            f"with the rendered slug; got content snippet: {content[:200]!r}"
        )

    def test_slug_substitution_varies(self, tmp_path: Path):
        # Render with a different slug; the literal must update accordingly.
        rendered = _render(tmp_path, variant="full", app_name="bar-app")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        assert "bar-app agent-context --json" in content, (
            "AGENT_CONTEXT.md slug substitution failed for 'bar-app'"
        )
        # And the wrong slug must NOT appear (would indicate a hardcoded value).
        assert "foo agent-context --json" not in content

    def test_mentions_identity_model(self, tmp_path: Path):
        # Per §B2 + §B5, the primer must describe the agent-key + actor-sub
        # identity model so agents know what auth shape to expect.
        rendered = _render(tmp_path, variant="full", app_name="demo-app")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        assert "agent key" in content
        assert "demo-app login" in content
        assert "Actor-Sub" in content, (
            "AGENT_CONTEXT.md must mention the X-<App>-Actor-Sub header model"
        )
        # The Logto M2M model and its token cache were removed.
        assert "M2M" not in content
        assert "Logto" not in content
        assert "token cache" not in content

    def test_mentions_config_file_location(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full", app_name="demo-app")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        assert ".config/demo-app/config.toml" in content, (
            "AGENT_CONTEXT.md must point at the slug-scoped config file"
        )

    def test_mentions_env_vars(self, tmp_path: Path):
        # The primer names the slug-prefixed variables so agents can grep.
        rendered = _render(tmp_path, variant="full", app_name="demo-app")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        # Slug → snake_case → UPPER for env-var prefix (matches §B3).
        for name in ("DEMO_APP_API_URL", "DEMO_APP_USER_SUB",
                     "DEMO_APP_AGENT_KEY_FILE", "DEMO_APP_AGENT_KEY"):
            assert name in content, f"AGENT_CONTEXT.md must list {name}"

    @pytest.mark.parametrize("code", [0, 1, 2, 3, 4, 5])
    def test_mentions_each_exit_code(self, tmp_path: Path, code: int):
        # §B2 exit-code contract: 0..5 each MUST appear so an agent reading
        # the primer knows the contract without `--json` introspection.
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "AGENT_CONTEXT.md").read_text()
        # Match "0 " or "0:" or "0 —" patterns rather than bare digit (would
        # collide with version strings etc.). Accepting any of those.
        assert (
            f"`{code}`" in content
            or f"{code} —" in content
            or f"{code} -" in content
            or f"{code}:" in content
            or f"| {code} |" in content
        ), (
            f"AGENT_CONTEXT.md must document exit code {code} (per spec §B2)"
        )


# ---------------------------------------------------------------------------
# README.md "Per-App Token Isolation" section.
# ---------------------------------------------------------------------------


class TestReadmePerAppIsolationSection:
    """README ships a Per-App Token Isolation section listing all 8 invariants."""

    def test_section_heading_present_full_variant(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "README.md").read_text()
        assert "Per-App Token Isolation" in content, (
            "README must contain a 'Per-App Token Isolation' section heading"
        )

    def test_section_heading_present_lightweight_api(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        content = (rendered / "README.md").read_text()
        assert "Per-App Token Isolation" in content

    @pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 7, 8])
    def test_invariant_n_present_full_variant(self, tmp_path: Path, n: int):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "README.md").read_text()
        assert f"Invariant {n}" in content, (
            f"README must mention 'Invariant {n}' literally so audits can grep "
            "for the canonical spec mapping"
        )

    @pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 7, 8])
    def test_invariant_n_present_lightweight_api(self, tmp_path: Path, n: int):
        rendered = _render(tmp_path, variant="lightweight-api")
        content = (rendered / "README.md").read_text()
        assert f"Invariant {n}" in content

    @pytest.mark.parametrize("target", ["render", "railway"])
    def test_invariant_4_names_no_admin_keystore(self, tmp_path: Path, target: str):
        # The admin keystore was removed with Logto. Invariant 4 now covers the
        # CLI's own logins, and names only this app's host.
        content = (_render(tmp_path, deploy_target=target) / "README.md").read_text()
        line = next(x for x in content.splitlines() if "Invariant 4" in x)
        assert "No bootstrap credentials at runtime" in line
        assert "keystore" not in line and "agentic-core-admin" not in line
        assert "static-dashboard" not in content


class TestReadmeStillHasOriginalContent:
    """The section is additive — existing README content stays intact."""

    def test_quick_start_still_present(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "README.md").read_text()
        # The original "Quick Start" section must still be there.
        assert "Quick Start" in content
        assert "uvicorn app.main:app" in content

    def test_deployment_section_still_present(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        content = (rendered / "README.md").read_text()
        assert "Deployment" in content
        assert "Railway" in content


# ---------------------------------------------------------------------------
# Docs follow the deploy target (render-deploy-target U3, R2 + R7).
# ---------------------------------------------------------------------------

DOC_FILES = [
    "README.md",
    "CLAUDE.md",
    "AGENTS.md",
    "PRODUCT.md",
    ".env.example",
    "AGENT_CONTEXT.md",
    ".claude/memory/MEMORY.md",
]


def _render_target(tmp_path: Path, target: str) -> Path:
    # Full variant, Google sign-in, no frontend.
    return _render(
        tmp_path, variant="full", include_frontend=False, deploy_target=target
    )


class TestRenderTargetDocs:
    """A Render app's docs describe Render and never Railway."""

    @pytest.mark.parametrize("doc", DOC_FILES)
    def test_no_railway_mention(self, tmp_path: Path, doc: str):
        content = (_render_target(tmp_path, "render") / doc).read_text()
        assert "railway" not in content.lower(), (
            f"{doc} of a Render app must not mention Railway"
        )

    def test_readme_describes_blueprint(self, tmp_path: Path):
        content = (_render_target(tmp_path, "render") / "README.md").read_text()
        assert "render.yaml" in content
        assert "railway.json" not in content
        assert "https://render.com/deploy?repo=" in content
        assert "New > Blueprint" in content
        assert "manual deploy" in content

    def test_readme_describes_runtime_facts(self, tmp_path: Path):
        content = (_render_target(tmp_path, "render") / "README.md").read_text()
        assert "alembic -c app/db/migrations/alembic.ini upgrade head" in content
        assert "ipAllowList: []" in content
        assert "render ssh" in content
        assert "auth_not_configured" in content

    def test_agents_md_describes_blueprint(self, tmp_path: Path):
        content = (_render_target(tmp_path, "render") / "AGENTS.md").read_text()
        assert "## Deployment (Render)" in content
        assert "render.yaml" in content
        assert "auth_not_configured" in content
        assert "render ssh" in content

    def test_backend_only_agents_md_describes_blueprint(self, tmp_path: Path):
        # The Railway deploy notes render only with a frontend. The Render
        # notes cover the Blueprint, so they render for every shape.
        rendered = _render(tmp_path, variant="full", deploy_target="render")
        content = (rendered / "AGENTS.md").read_text()
        assert "## Deployment (Render)" in content

    def test_readme_keeps_cli_secrets_off_web_service(self, tmp_path: Path):
        content = (_render_target(tmp_path, "render") / "README.md").read_text()
        assert "Do not add CLI-only secrets to `render.yaml`" in content
        assert "Render passes every service env var to the Docker build" in content


class TestRailwayTargetDocs:
    """A Railway app keeps its Railway docs (R7)."""

    def test_readme_mentions_railway(self, tmp_path: Path):
        content = (_render_target(tmp_path, "railway") / "README.md").read_text()
        assert "Railway" in content
        assert "railway.json" in content
        assert "render.yaml" not in content

    def test_agents_md_keeps_railway_section(self, tmp_path: Path):
        # The Railway section renders only with a frontend (Google + Expo).
        rendered = _render(
            tmp_path, variant="full", include_frontend=True, deploy_target="railway"
        )
        content = (rendered / "AGENTS.md").read_text()
        assert "## Deployment (Railway)" in content
        assert "### Railway CVE scanner" in content
        assert "Deployment (Render)" not in content


@pytest.mark.parametrize("target", ["render", "railway"])
class TestPlaceholderMarkers:
    """``.env.example`` markers are the tokens the docs describe."""

    def test_env_example_has_no_scaffold_markers(self, tmp_path: Path, target: str):
        # create-app fills nothing in .env.example: the Logto client IDs that
        # <generated-by-scaffold> stood for were removed with Logto.
        content = (_render_target(tmp_path, target) / ".env.example").read_text()
        assert "<generated-by-scaffold>" not in content
        assert "<set-in-railway>" not in content
        assert "LOGTO" not in content

    def test_readme_names_every_env_example_marker(self, tmp_path: Path, target: str):
        # Google apps ship empty values, so this guards any marker added later.
        rendered = _render_target(tmp_path, target)
        env = (rendered / ".env.example").read_text()
        readme = (rendered / "README.md").read_text()
        markers = set(re.findall(r"^[A-Z_]+=(<[a-z-]+>)$", env, re.M))
        for marker in markers:
            assert f"`{marker}`" in readme, f"README must describe {marker}"
        assert "__SET_IN_RAILWAY__" not in readme

    def test_docs_do_not_claim_host_injects_database_url(
        self, tmp_path: Path, target: str
    ):
        content = (_render_target(tmp_path, target) / "AGENTS.md").read_text()
        assert "auto-injects" not in content
