"""The CLI and the generated app must agree. Nothing here is mocked.

These tests render the REAL template and check values that two places must
share: the install commands in the Dockerfile and CI, and the Copier answers
file that `copier update` reads. A unit test that mocks one side cannot catch
a drift between the two sides; only a comparison can.

The Logto checks that were here (API resource, scopes, roles, env var names)
were removed with Logto. Tags ``last-logto`` and ``logto-final`` keep them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SLUG = "contract-app"


def _copy(tmp_path_factory, name: str, *data: str) -> Path:
    import subprocess

    from tests.conftest import COPIER_BIN, TEMPLATE_DIR  # noqa: PLC0415

    dst = tmp_path_factory.mktemp(name) / "output"
    dst.mkdir(parents=True, exist_ok=True)
    args = [
        COPIER_BIN, "copy", str(TEMPLATE_DIR), str(dst),
        "--trust", "--skip-tasks", "--defaults",
        "--data", f"app_name={SLUG}",
        "--data", "app_description=contract fixture",
        "--data", "github_user=testuser",
        "--data", "auth_provider=google",
        "--data", "deploy_target=render",
    ]
    for item in data:
        args += ["--data", item]
    subprocess.run(args, check=True, capture_output=True, text=True)
    return dst / SLUG


@pytest.fixture(scope="module")
def app_dir(tmp_path_factory) -> Path:
    """A Google app with no frontend, rendered once for the whole module."""
    return _copy(tmp_path_factory, "contract", "include_frontend=false")


@pytest.fixture(scope="module")
def expo_app_dir(tmp_path_factory) -> Path:
    """An app with the frontend (Expo, Google sign-in), for the pnpm checks."""
    return _copy(
        tmp_path_factory, "contract-expo",
        "include_frontend=true", "frontend_framework=expo",
    )


def _read(app_dir: Path, rel: str) -> str:
    p = app_dir / rel
    assert p.exists(), f"generated app is missing {rel}"
    return p.read_text()


# ---------------------------------------------------------------------------
# 1. Install commands must agree across the three places that install
# ---------------------------------------------------------------------------


class TestPnpmInstallConsistency:
    @pytest.fixture
    def app_dir(self, expo_app_dir):
        """Only an app with the frontend installs with pnpm."""
        return expo_app_dir

    def test_dockerfile_ci_and_eas_use_the_same_flag(self, app_dir):
        """pnpm turns --frozen-lockfile on by default when CI=true, so a
        disagreement here shows up only in CI or only in the Docker build."""
        dockerfile = _read(app_dir, "Dockerfile")
        ci = _read(app_dir, ".github/workflows/ci.yml")

        def installs(text: str) -> list[str]:
            """Each `pnpm install` command and the lockfile test, comments left out."""
            code = "\n".join(
                line for line in text.splitlines() if not line.lstrip().startswith("#")
            )
            return re.findall(
                r"\[ -f pnpm-lock\.yaml \]|pnpm install(?: --(?:no-)?frozen-lockfile)?", code
            )

        assert installs(dockerfile) == installs(ci), (
            f"Dockerfile runs {installs(dockerfile)!r} but CI runs {installs(ci)!r}"
        )
        assert installs(ci) == [
            "[ -f pnpm-lock.yaml ]",
            "pnpm install --frozen-lockfile",
            "pnpm install --no-frozen-lockfile",
        ]

    def test_setup_node_cache_only_if_a_lockfile_ships(self, app_dir):
        """`cache: "pnpm"` makes setup-node derive a key from a lockfile and
        hard-error when there is none — before install even runs."""
        ci = _read(app_dir, ".github/workflows/ci.yml")
        caches_pnpm = re.search(r'^\s*cache:\s*["\']pnpm["\']', ci, re.M) is not None
        assert caches_pnpm == (app_dir / "pnpm-lock.yaml").exists(), (
            "CI enables setup-node's pnpm cache but no pnpm-lock.yaml ships"
        )

    def test_frozen_lockfile_only_when_the_app_has_a_lockfile(self, app_dir):
        """--frozen-lockfile with no lockfile is ERR_PNPM_NO_LOCKFILE.

        The template ships no pnpm-lock.yaml. The builder's first local
        `pnpm install` writes one. So the Dockerfile and CI must check for the
        file before they use --frozen-lockfile.
        """
        assert not (app_dir / "pnpm-lock.yaml").exists()
        for rel in ("Dockerfile", ".github/workflows/ci.yml"):
            text = _read(app_dir, rel)
            assert text.index("[ -f pnpm-lock.yaml ]") < text.index(
                "pnpm install --frozen-lockfile"
            ), rel


class TestUvInstallConsistency:
    """create-app writes uv.lock with the local uv. The Dockerfile and CI
    install it with their pinned uv. All three must agree on the version."""

    @pytest.fixture(params=["api", "expo"])
    def app_dir(self, request, app_dir, expo_app_dir):
        """The backend install is the same with and without the frontend."""
        return app_dir if request.param == "api" else expo_app_dir

    def test_dockerfile_and_ci_pin_the_cli_uv_version(self, app_dir):
        from agentic_app_bootstrap.bootstrap import uv  # noqa: PLC0415

        dockerfile = _read(app_dir, "Dockerfile")
        ci = _read(app_dir, ".github/workflows/ci.yml")
        assert re.findall(r"ghcr\.io/astral-sh/uv:([^\s]+)", dockerfile) == [uv.UV_VERSION]
        setup = re.search(
            r"astral-sh/setup-uv@v[\d.]+\s*\n\s*with:\s*\n(?:\s*#.*\n)*\s*version:\s*\"([^\"]+)\"",
            ci,
        )
        assert setup is not None, "CI has no astral-sh/setup-uv step with a version input"
        assert setup.group(1) == uv.UV_VERSION

    def test_min_version_is_not_newer_than_the_pinned_version(self):
        from agentic_app_bootstrap.bootstrap import uv  # noqa: PLC0415

        pinned = tuple(int(part) for part in uv.UV_VERSION.split("."))
        assert uv.UV_MIN_VERSION <= pinned

    def test_dockerfile_and_ci_use_the_same_lock_check(self, app_dir):
        """Both install locked only when uv.lock exists, and unlocked otherwise."""

        def installs(text: str) -> list[str]:
            code = "\n".join(
                line for line in text.splitlines() if not line.lstrip().startswith("#")
            )
            return re.findall(r"\[ -f uv\.lock \]|uv sync(?: --locked)?", code)

        expected = ["[ -f uv.lock ]", "uv sync --locked", "uv sync"]
        assert installs(_read(app_dir, ".github/workflows/ci.yml")) == expected
        # The Dockerfile then installs the app itself, against the uv.lock
        # that the first step used or wrote.
        assert installs(_read(app_dir, "Dockerfile")) == [*expected, "uv sync --locked"]


# ---------------------------------------------------------------------------
# 2. The template must stay updatable
# ---------------------------------------------------------------------------


class TestUpdatability:
    def test_answers_file_lands_inside_the_app(self, app_dir):
        """Without this, `copier update` cannot run and no template fix can
        ever reach an already-generated app."""
        assert (app_dir / ".copier-answers.yml").exists(), (
            ".copier-answers.yml is not in the generated app — it is probably "
            "at the destination root, i.e. in the shared parent directory that "
            "holds every sibling app, where the next create-app overwrites it"
        )

    def test_answers_file_records_every_question(self, app_dir):
        """A hand-maintained subset silently drops questions added later, and
        `copier update` then re-answers them from defaults. auth_provider
        matters most: its default stays "logto", which the template refuses."""
        import yaml

        answers = yaml.safe_load((app_dir / ".copier-answers.yml").read_text())
        for q in ("app_name", "variant", "with_db", "include_frontend",
                  "deploy_target", "auth_provider"):
            assert q in answers, f"{q} missing from .copier-answers.yml"
        assert answers["auth_provider"] == "google"
