"""The generated app installs Python packages with uv and its uv.lock.

The Dockerfile and CI run `uv sync --locked` when the app has uv.lock, and an
unlocked `uv sync` with a warning when it has none. The runtime image carries
the virtual environment but not the uv binary. The Dockerfile and CI must
install the same way; tests/contract keeps the uv version pins equal.
"""

import fnmatch
import re
import subprocess

import pytest
import yaml

UV_IMAGE = "ghcr.io/astral-sh/uv:0.14.0"

# Every supported shape of the backend install. The Expo frontend needs a
# database, so a frontend app always has one.
VARIANTS = [
    pytest.param(
        {"include_frontend": frontend, "with_db": db, "file_config": files},
        id="-".join([
            "expo" if frontend else "api", "db" if db else "nodb", "files" if files else "env",
        ]),
    )
    for frontend, db in [(True, True), (False, True), (False, False)]
    for files in (True, False)
]


def _stages(dockerfile: str) -> list[str]:
    """The text of each build stage, from its FROM line to the next one."""
    parts = re.split(r"^(?=FROM )", dockerfile, flags=re.M)
    return [part for part in parts if part.startswith("FROM ")]


def _stage(dockerfile: str, name: str) -> str:
    matches = [s for s in _stages(dockerfile) if s.splitlines()[0].endswith(f" AS {name}")]
    assert len(matches) == 1, f"no single stage named {name}"
    return matches[0]


def _runs(text: str) -> list[str]:
    """The shell command of each RUN step, with line continuations joined."""
    joined = text.replace("\\\n", " ")
    return [line.removeprefix("RUN ") for line in joined.splitlines() if line.startswith("RUN ")]


def _ci_backend_steps(app):
    ci = yaml.safe_load((app / ".github" / "workflows" / "ci.yml").read_text())
    return ci["jobs"]["backend"]["steps"]


def _code(text: str) -> str:
    """The text without comment lines."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


@pytest.fixture(params=VARIANTS)
def variant_app(request, copier_copy):
    """A rendered app for each variant, with the answers that made it."""
    return request.param, copier_copy(**request.param)


class TestDockerfile:
    def test_uv_comes_from_the_pinned_image_in_the_build_stage_only(self, variant_app):
        _, app = variant_app
        dockerfile = (app / "Dockerfile").read_text()
        build = _stage(dockerfile, "python-build")
        assert f"COPY --from={UV_IMAGE} /uv /bin/uv" in build
        assert dockerfile.count("ghcr.io/astral-sh/uv") == 1

    def test_runtime_stage_has_no_uv(self, variant_app):
        _, app = variant_app
        runtime = _stages((app / "Dockerfile").read_text())[-1]
        code = _code(runtime)
        assert "astral-sh/uv" not in code
        assert "/bin/uv" not in code
        assert not any("uv " in run for run in _runs(code))

    def test_both_python_stages_use_the_same_base_image(self, variant_app):
        """The virtual environment links to the build stage's Python."""
        _, app = variant_app
        stages = _stages((app / "Dockerfile").read_text())
        build = _stage("".join(stages), "python-build")
        runtime = stages[-1]
        assert build.splitlines()[0] == "FROM python:3.15-slim AS python-build"
        assert runtime.splitlines()[0] == "FROM python:3.15-slim"

    def test_no_pip_and_no_requirements_txt(self, variant_app):
        _, app = variant_app
        code = _code((app / "Dockerfile").read_text())
        assert "pip install" not in code
        assert "requirements.txt" not in code
        assert not (app / "requirements.txt").exists()

    def test_lockfile_and_pyproject_are_copied_before_the_dependency_install(self, variant_app):
        _, app = variant_app
        build = _stage((app / "Dockerfile").read_text(), "python-build")
        copy = "COPY pyproject.toml uv.lock* ./"
        assert copy in build
        deps = build.index("--no-install-project")
        assert build.index(copy) < deps < build.index("COPY app/ app/")

    def test_installs_are_locked_and_without_extras(self, variant_app):
        _, app = variant_app
        build = _stage((app / "Dockerfile").read_text(), "python-build")
        runs = [run for run in _runs(build) if "uv sync" in run]
        assert len(runs) == 2, runs
        deps, project = runs
        assert "uv sync --locked --no-install-project" in deps
        assert project.startswith("uv sync --locked ")
        assert "--no-install-project" not in project
        for run in runs:
            assert "--extra" not in run
            assert "--all-extras" not in run
            assert "--no-python-downloads" in run

    def test_editable_install_only_with_file_config(self, variant_app):
        """app/config_files.py finds config/ next to the app/ source folder."""
        answers, app = variant_app
        dockerfile = (app / "Dockerfile").read_text()
        build = _stage(dockerfile, "python-build")
        project = [run for run in _runs(build) if "uv sync" in run][-1]
        assert ("--no-editable" in project) is not answers["file_config"]
        has_config_copy = "COPY --from=python-build /app/config config/" in dockerfile
        assert has_config_copy is answers["file_config"]
        assert ("COPY config/ config/" in build) is answers["file_config"]

    def test_runtime_stage_runs_from_the_venv_as_non_root(self, variant_app):
        answers, app = variant_app
        runtime = _stages((app / "Dockerfile").read_text())[-1]
        assert "COPY --from=python-build /app/.venv .venv" in runtime
        assert "COPY --from=python-build /app/app app/" in runtime
        assert 'ENV PATH="/app/.venv/bin:$PATH"' in runtime
        assert "WORKDIR /app" in runtime
        assert "adduser --system --ingroup app app" in runtime
        assert "\nUSER app\n" in runtime
        assert runtime.rstrip().endswith(
            "CMD uvicorn app.main:app --no-access-log --host 0.0.0.0 --port ${PORT:-8080}"
        )
        assert "ca-certificates" in runtime
        assert ("frontend-build" in runtime) is answers["include_frontend"]

    def test_render_pre_deploy_command_is_a_venv_script(self, copier_copy):
        """Render runs the migrate command by name, so it must be on PATH."""
        app = copier_copy(include_frontend=False, with_db=True)
        blueprint = yaml.safe_load((app / "render.yaml").read_text())
        command = blueprint["services"][0]["preDeployCommand"]
        assert command == "test-app-migrate"
        pyproject = (app / "pyproject.toml").read_text()
        assert f'{command} = "app.db.migrate:main"' in pyproject


class TestCi:
    def test_backend_job_uses_pinned_setup_uv(self, variant_app):
        _, app = variant_app
        steps = _ci_backend_steps(app)
        setup = [s for s in steps if str(s.get("uses", "")).startswith("astral-sh/setup-uv@")]
        assert len(setup) == 1
        assert setup[0]["uses"] == "astral-sh/setup-uv@v10.4.2"
        assert setup[0]["with"]["version"] == "0.14.0"
        python = [s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python@")]
        assert python and python[0]["with"]["python-version"] == "3.15"

    def test_backend_job_installs_locked_and_runs_through_uv(self, variant_app):
        _, app = variant_app
        steps = _ci_backend_steps(app)
        runs = [s["run"] for s in steps if "run" in s]
        joined = "\n".join(runs)
        assert "uv sync --locked --extra dev" in joined
        assert "uv run ruff check ." in runs
        assert "uv run pytest" in runs
        assert "pip install" not in joined

    def test_client_job_only_with_frontend(self, variant_app):
        answers, app = variant_app
        ci = yaml.safe_load((app / ".github" / "workflows" / "ci.yml").read_text())
        assert ("client" in ci["jobs"]) is answers["include_frontend"]
        if answers["include_frontend"]:
            assert "astral-sh/setup-uv" not in yaml.safe_dump(ci["jobs"]["client"])


@pytest.mark.parametrize(("has_lockfile", "expected"), [
    (True, "sync --locked --extra dev"),
    (False, "sync --extra dev"),
])
@pytest.mark.parametrize("source", ["Dockerfile", "ci"])
def test_install_is_locked_only_with_a_lockfile(
    copier_copy, tmp_path, source, has_lockfile, expected
):
    """Run the real install command with a stub uv, with and without uv.lock."""
    app = copier_copy(include_frontend=False, file_config=True)
    if source == "Dockerfile":
        build = _stage((app / "Dockerfile").read_text(), "python-build")
        script = next(run for run in _runs(build) if "uv.lock" in run)
        flags = " --no-install-project --no-dev --link-mode copy --no-cache --no-python-downloads"
        expected = expected.replace(" --extra dev", flags)
    else:
        steps = _ci_backend_steps(app)
        script = next(s["run"] for s in steps if s.get("name") == "Install dependencies")
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "uv"
    stub.write_text('#!/bin/sh\necho "$@"\n')
    stub.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    if has_lockfile:
        (work / "uv.lock").write_text("version = 1\n")
    result = subprocess.run(
        ["sh", "-c", script],
        cwd=work,
        capture_output=True,
        text=True,
        env={"PATH": f"{stub_dir}:/usr/bin:/bin"},
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    # The stub prints each uv call; uv must run exactly once.
    calls = [line for line in result.stdout.splitlines() if line.startswith("sync")]
    assert calls == [expected]
    # The no-lockfile path tells the builder to commit one.
    assert ("uv.lock" in result.stdout + result.stderr) is not has_lockfile


class TestIgnoreFiles:
    @staticmethod
    def _patterns(path) -> list[str]:
        lines = [line.strip() for line in path.read_text().splitlines()]
        return [line for line in lines if line and not line.startswith(("#", "!"))]

    def test_dockerignore_keeps_uv_lock_and_drops_venv(self, copier_copy):
        app = copier_copy(include_frontend=True)
        patterns = self._patterns(app / ".dockerignore")
        assert ".venv" in patterns
        assert not [p for p in patterns if fnmatch.fnmatch("uv.lock", p.removeprefix("**/"))]

    def test_gitignore_does_not_ignore_uv_lock(self, copier_copy):
        app = copier_copy(include_frontend=True)
        subprocess.run(["git", "init", "-q"], cwd=app, check=True)
        result = subprocess.run(
            ["git", "check-ignore", "-q", "uv.lock"], cwd=app, capture_output=True
        )
        # Exit 1: the path is not ignored.
        assert result.returncode == 1
        venv = subprocess.run(["git", "check-ignore", "-q", ".venv/"], cwd=app)
        assert venv.returncode == 0
