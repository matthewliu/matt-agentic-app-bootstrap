"""Tests for the full and lightweight-api Copier variants (Task #15).

What each variant SHIPS:

| variant          | app/ (FastAPI) | client/   | app/cli/ |
|------------------|----------------|-----------|----------|
| full             | yes            | yes       | yes      |
| lightweight-api  | yes            | NO        | yes      |

`client/` is the Expo app. Only the full variant renders it. The Vite frontend
was removed. The static-dashboard variant was removed with Logto sign-in;
copier.yml refuses it with a message that names the logto-final tag.

The template paths still read copier.yml's computed variables
(`include_backend`, `include_cli`), which are now always true.

These tests use the in-process Copier wrapper (`render_template`) so a full
render is sub-second — same fixture style as test_template_cli_rendering.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_app_bootstrap.bootstrap import template as template_mod


REPO_ROOT = Path(__file__).parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "templates" / "mini-app"


def _render(
    tmp_path: Path,
    *,
    variant: str,
    app_name: str = "demo-app",
    include_frontend: bool | None = None,
) -> Path:
    """Render the template and return the path to the rendered app dir.

    ``include_frontend`` defaults to the orchestrator's
    derivation (``variant == 'full'``) when not overridden, mirroring how the
    real `create-app` command computes them from `variant`.
    """
    if include_frontend is None:
        include_frontend = variant == "full"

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
            "deploy_target": "render",
            # Every frontend is the Expo app.
            **({"frontend_framework": "expo"} if include_frontend else {}),
        },
        variant=variant,
    )
    return out / app_name


# ---------------------------------------------------------------------------
# Acceptance criteria for task #15 (one test per AC).
# ---------------------------------------------------------------------------


class TestFullVariant:
    """AC: full variant renders app/ and frontend/."""

    def test_full_renders_app_main(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert (rendered / "app" / "main.py").exists(), (
            "full variant must render app/main.py"
        )

    def test_full_renders_app_db(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert (rendered / "app" / "db" / "engine.py").exists()
        assert (rendered / "app" / "db" / "models.py").exists()

    def test_full_renders_frontend(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert (rendered / "client" / "package.json").exists(), (
            "full variant must render client/ (the Expo app)"
        )
        assert not (rendered / "frontend").exists()

    def test_full_omits_retired_native_files(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="full")
        assert not (rendered / "mobile").exists()
        assert not (rendered / ".easignore").exists()


class TestLightweightApiVariant:
    """AC: lightweight-api renders app/ + cli/, but NO frontend/ or mobile/."""

    def test_renders_app_main(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert (rendered / "app" / "main.py").exists(), (
            "lightweight-api variant must render app/main.py (FastAPI)"
        )

    def test_renders_app_db(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert (rendered / "app" / "db" / "engine.py").exists(), (
            "lightweight-api variant must render app/db/engine.py (Postgres)"
        )

    def test_renders_app_cli(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert (rendered / "app" / "cli" / "main.py").exists(), (
            "lightweight-api variant must render app/cli/ (R10 — auth shipped)"
        )

    def test_no_frontend_dir(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert not (rendered / "client").exists(), "lightweight-api must NOT render client/"
        assert not (rendered / "frontend").exists(), (
            "lightweight-api must NOT render frontend/"
        )

    def test_no_mobile_dir(self, tmp_path: Path):
        rendered = _render(tmp_path, variant="lightweight-api")
        assert not (rendered / "mobile").exists(), (
            "lightweight-api must NOT render mobile/"
        )

    def test_no_root_package_json(self, tmp_path: Path):
        # Root package.json is a workspace marker for the pnpm monorepo —
        # only meaningful when a frontend exists.
        rendered = _render(tmp_path, variant="lightweight-api")
        assert not (rendered / "package.json").exists(), (
            "lightweight-api must NOT render root package.json (no JS workspace)"
        )


class TestStaticDashboardIsRefused:
    """The static-dashboard variant was removed with Logto sign-in."""

    def test_wrapper_refuses_the_variant(self, tmp_path: Path):
        with pytest.raises(ValueError, match="static-dashboard"):
            _render(tmp_path, variant="static-dashboard")
        assert not (tmp_path / "out" / "demo-app").exists()

    def test_copier_refuses_the_recorded_answer(self, copier_copy, tmp_path: Path):
        # An old static-dashboard app recorded this answer. A direct Copier run
        # (copy, recopy, or update) must stop with the message, not change it.
        with pytest.raises(RuntimeError, match="no longer has the static-dashboard") as exc:
            copier_copy(variant="static-dashboard")
        assert "logto-final" in str(exc.value)
        assert not (tmp_path / "output" / "test-app" / "app").exists()


class TestComputedVariables:
    """copier.yml computed variables (include_backend etc.) are wired."""

    @pytest.mark.parametrize("name", ["include_backend", "include_cli"])
    def test_backend_and_cli_are_always_on(self, name: str):
        """Every variant has a backend and a CLI since static-dashboard was removed."""
        import yaml

        with open(TEMPLATE_DIR / "copier.yml") as f:
            config = yaml.safe_load(f)

        assert config[name]["default"] is True
        # Computed — never prompted.
        assert config[name].get("when") is False, (
            f"{name} must have when:false (computed, never prompted)"
        )
        assert "static-dashboard" in config["variant"]["choices"], (
            "keep the choice so an old answer reaches the validator message"
        )

    def test_include_frontend_consistent(self):
        """include_frontend default still works for non-default variants."""
        # The user-facing default stays true (full), but the computed
        # expression in the orchestrator passes the variant-derived value
        # explicitly. The copier.yml field itself stays as a user toggle.
        import yaml

        with open(TEMPLATE_DIR / "copier.yml") as f:
            config = yaml.safe_load(f)
        assert config["include_frontend"]["default"] is True


class TestVariantRenderCleanliness:
    """No Jinja remnants or stray empty dirs across all variants."""

    @pytest.mark.parametrize("variant", ["full", "lightweight-api"])
    def test_no_jinja_remnants(self, tmp_path: Path, variant: str):
        rendered = _render(tmp_path, variant=variant)
        for f in rendered.rglob("*"):
            text_suffixes = (".py", ".ini", ".yml", ".yaml", ".json", ".md", ".toml")
            # mobile_auth.py is copied verbatim (no .jinja suffix); its "{{" is
            # a Python f-string brace escape in the consent page's CSS.
            if f.relative_to(rendered).as_posix() == "app/routes/mobile_auth.py":
                continue
            if f.is_file() and f.suffix in text_suffixes:
                content = f.read_text()
                # Variable left un-substituted
                assert "{{" not in content, (
                    f"variant={variant}: Jinja '{{{{' remnant in {f.relative_to(rendered)}"
                )
                # Block left un-rendered (allow Jinja inside templates that
                # were meant to be docs, but our generated files don't have
                # them)
                assert "{%" not in content, (
                    f"variant={variant}: Jinja '{{%' remnant in {f.relative_to(rendered)}"
                )

    @pytest.mark.parametrize("variant", ["full", "lightweight-api"])
    def test_no_empty_gate_dirs(self, tmp_path: Path, variant: str):
        """No literal '{% if ... %}' directory names left in the output."""
        rendered = _render(tmp_path, variant=variant)
        for p in rendered.rglob("*"):
            assert "{%" not in p.name, (
                f"variant={variant}: unrendered Jinja gate in path: {p.relative_to(rendered)}"
            )
            assert "{{" not in p.name, (
                f"variant={variant}: unrendered Jinja var in path: {p.relative_to(rendered)}"
            )
