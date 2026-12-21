"""Generated apps ship one design-token source, light and dark mode, named
breakpoints, and a DESIGN.md that explains them.

The frontend is the Expo app in `client/` (web, iOS, and Android). Its token
file is `client/src/design/tokens.ts`.
"""

from __future__ import annotations

import re

import pytest


@pytest.fixture
def google_app(copier_copy):
    return copier_copy(
        app_name="dapp",
        include_frontend=True,
        auth_provider="google",
        deploy_target="render",
    )


def _tokens(app) -> str:
    return (app / "client" / "src" / "design" / "tokens.ts").read_text()


def test_tokens_hold_every_design_category(google_app):
    tokens = _tokens(google_app)
    assert "export const tokens = {" in tokens
    for name in ("light", "dark", "radius", "space", "font", "motion", "breakpoints", "shadow"):
        assert f"  {name}: " in tokens, name
    assert "breakpoints: { md: 768, lg: 1024 }" in tokens


def test_tailwind_config_holds_no_design_values(google_app):
    """Values live in tokens.ts only, so one edit changes the whole app."""
    config = (google_app / "client" / "tailwind.config.ts").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", config)
    assert "screens: px(tokens.breakpoints)" in config


def test_theme_is_applied_before_first_paint(google_app):
    html = (google_app / "client" / "src" / "app" / "+html.tsx").read_text()
    assert 'localStorage.getItem("appearance")' in html
    assert "prefers-color-scheme: dark" in html
    assert 'classList.toggle("dark",d)' in html


def test_pages_have_the_appearance_toggle(google_app):
    page = (google_app / "client" / "src" / "components" / "page.tsx").read_text()
    assert "AppearanceToggle" in page


def test_design_md_explains_tokens_themes_breakpoints_and_impeccable(google_app):
    design = (google_app / "DESIGN.md").read_text()
    assert design.startswith("# dapp design\n")
    assert "client/src/design/tokens.ts" in design
    assert "| tablet | 768 px | `md:` |" in design
    assert "/impeccable" in design
    assert "frontend/" not in design


def test_backend_only_app_has_no_design_md(copier_copy):
    app = copier_copy(app_name="bapp", include_frontend=False)
    assert not (app / "DESIGN.md").exists()


def test_agents_md_points_to_design_md(google_app):
    assert "DESIGN.md" in (google_app / "AGENTS.md").read_text()


def _theme_colors(tokens: str, theme: str) -> dict[str, str]:
    """Read one theme's color map from tokens.ts (the file is plain data)."""
    block = tokens.split(f"  {theme}: {{", 1)[1].split("} satisfies ColorTokens", 1)[0]
    return dict(re.findall(r'(\w+): "(#[0-9a-f]{6})"', block))


def _contrast(a: str, b: str) -> float:
    def lum(h: str) -> float:
        rgb = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_colors_meet_wcag_aa_in_both_themes(google_app, theme):
    """DESIGN.md promises 4.5:1 for text. Check every text and background pair."""
    c = _theme_colors(_tokens(google_app), theme)
    pairs = [
        ("ink", "canvas"),
        ("ink", "surface"),
        ("ink2", "canvas"),
        ("ink2", "surface"),
        ("muted", "canvas"),
        ("muted", "surface"),
        ("danger", "canvas"),
        ("danger", "surface"),
        ("onAccent", "accent"),
        ("signinInk", "signinBg"),
    ]
    for fg, bg in pairs:
        ratio = _contrast(c[fg], c[bg])
        assert ratio >= 4.5, f"{theme}: {fg} on {bg} is {ratio:.2f}:1"


def test_google_login_button_uses_the_brand_tokens(google_app):
    page = (google_app / "client" / "src" / "app" / "login.tsx").read_text()
    assert "bg-signin-bg" in page and "text-signin-ink" in page
    assert "text-white" not in page
