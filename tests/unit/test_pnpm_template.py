"""Tests for pnpm workspace and root config template rendering."""

import json
import subprocess

import pytest
import yaml


def _dockerfile_install_script(dockerfile: str) -> str:
    """The shell command of the Dockerfile RUN step that runs `pnpm install`."""
    joined = dockerfile.replace("\\\n", " ")
    runs = [
        line.removeprefix("RUN ")
        for line in joined.splitlines()
        if line.startswith("RUN ") and "pnpm install" in line
    ]
    assert len(runs) == 1, runs
    return runs[0]


class TestRootPackageJson:
    """Test root package.json generation."""

    def test_root_package_json_exists(self, copier_copy):
        """Root package.json generated when include_frontend=true."""
        result_dir = copier_copy(include_frontend=True)
        assert (result_dir / "package.json").exists()

    def test_root_package_json_not_generated_when_no_frontend(self, copier_copy):
        """Root package.json NOT generated when include_frontend=false."""
        result_dir = copier_copy(include_frontend=False)
        assert not (result_dir / "package.json").exists()

    def test_pnpm_overrides(self, copier_copy):
        """Root package.json has pnpm.overrides section for CVE packages."""
        result_dir = copier_copy(include_frontend=True)
        with open(result_dir / "package.json") as f:
            pkg = json.load(f)
        assert "pnpm" in pkg
        assert "overrides" in pkg["pnpm"]
        assert "react-server-dom-webpack" in pkg["pnpm"]["overrides"]

    def test_root_package_json_is_private(self, copier_copy):
        """Root package.json has private: true."""
        result_dir = copier_copy(include_frontend=True)
        with open(result_dir / "package.json") as f:
            pkg = json.load(f)
        assert pkg["private"] is True

    def test_root_package_json_has_app_name(self, copier_copy):
        """Root package.json name includes app name."""
        result_dir = copier_copy(app_name="my-cool-app", include_frontend=True)
        with open(result_dir / "package.json") as f:
            pkg = json.load(f)
        assert "my-cool-app" in pkg["name"]


class TestPnpmWorkspace:
    """Test pnpm-workspace.yaml generation."""

    def test_pnpm_workspace_yaml(self, copier_copy):
        """pnpm-workspace.yaml exists when include_frontend=true."""
        result_dir = copier_copy(include_frontend=True)
        assert (result_dir / "pnpm-workspace.yaml").exists()

    def test_workspace_ignores_old_mobile_choice(self, copier_copy):
        """An old Copier answer must not bring back the mobile workspace."""
        result_dir = copier_copy(include_frontend=True, include_mobile=True)
        with open(result_dir / "pnpm-workspace.yaml") as f:
            ws = yaml.safe_load(f)
        assert ws["packages"] == ["client", "shared"]
        assert not (result_dir / "mobile").exists()

    def test_no_pnpm_workspace_when_no_frontend(self, copier_copy):
        """When include_frontend=false, no pnpm-workspace.yaml generated."""
        result_dir = copier_copy(include_frontend=False)
        assert not (result_dir / "pnpm-workspace.yaml").exists()


class TestNpmrc:
    """Test .npmrc generation."""

    def test_npmrc_hoisted(self, copier_copy):
        """`.npmrc` contains node-linker=hoisted."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / ".npmrc").read_text()
        assert "node-linker=hoisted" in content

    def test_npmrc_not_generated_when_no_frontend(self, copier_copy):
        """`.npmrc` NOT generated when include_frontend=false."""
        result_dir = copier_copy(include_frontend=False)
        assert not (result_dir / ".npmrc").exists()


class TestDockerfile:
    """Test Dockerfile pnpm integration."""

    def test_dockerfile_uses_pnpm(self, copier_copy):
        """Dockerfile installs with pnpm, frozen when the app has a lockfile."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "Dockerfile").read_text()
        assert "pnpm install --frozen-lockfile" in content
        assert "pnpm install --no-frozen-lockfile" in content

    def test_dockerfile_copies_the_lockfile_before_install(self, copier_copy):
        """The glob copies pnpm-lock.yaml when it exists and allows a new app without one."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "Dockerfile").read_text()
        copy = "COPY package.json pnpm-workspace.yaml .npmrc pnpm-lock.yaml* ./"
        assert copy in content
        assert content.index(copy) < content.index("pnpm install --frozen-lockfile")

    @pytest.mark.parametrize(
        ("has_lockfile", "expected"),
        [(True, "install --frozen-lockfile"), (False, "install --no-frozen-lockfile")],
    )
    @pytest.mark.parametrize("source", ["Dockerfile", "ci"])
    def test_install_is_frozen_only_with_a_lockfile(
        self, copier_copy, tmp_path, source, has_lockfile, expected
    ):
        """Run the real install command with a stub pnpm, with and without pnpm-lock.yaml."""
        result_dir = copier_copy(include_frontend=True)
        if source == "Dockerfile":
            script = _dockerfile_install_script((result_dir / "Dockerfile").read_text())
        else:
            ci = yaml.safe_load((result_dir / ".github" / "workflows" / "ci.yml").read_text())
            steps = ci["jobs"]["client"]["steps"]
            script = next(s["run"] for s in steps if s.get("name") == "Install dependencies")
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "pnpm"
        stub.write_text('#!/bin/sh\necho "$@"\n')
        stub.chmod(0o755)
        work = tmp_path / "work"
        work.mkdir()
        if has_lockfile:
            (work / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
        result = subprocess.run(
            ["sh", "-c", script],
            cwd=work,
            capture_output=True,
            text=True,
            env={"PATH": f"{stub_dir}:/usr/bin:/bin"},
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        # The stub prints each pnpm call; pnpm must run exactly once.
        calls = [line for line in result.stdout.splitlines() if line.startswith("install")]
        assert calls == [expected]
        # The no-lockfile path tells the builder to commit one.
        assert ("pnpm-lock.yaml" in result.stdout + result.stderr) is not has_lockfile

    def test_dockerfile_no_npm(self, copier_copy):
        """Dockerfile does NOT contain npm ci or npm install."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "Dockerfile").read_text()
        assert "npm ci" not in content
        assert "npm install" not in content or "npm i -g pnpm" in content

    def test_dockerfile_copies_shared(self, copier_copy):
        """Dockerfile copies shared/ into build stage."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "Dockerfile").read_text()
        assert "shared/" in content

    def test_dockerfile_no_frontend_stage_when_disabled(self, copier_copy):
        """Backend-only Dockerfile has no frontend build stage."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "Dockerfile").read_text()
        assert "frontend-build" not in content
        assert "pnpm" not in content


class TestGitignore:
    """Test .gitignore updates."""

    def test_gitignore_package_lock(self, copier_copy):
        """.gitignore includes package-lock.json."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / ".gitignore").read_text()
        assert "package-lock.json" in content

    def test_gitignore_mobile_env(self, copier_copy):
        """.gitignore includes mobile/.env."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / ".gitignore").read_text()
        assert "mobile/.env" in content
