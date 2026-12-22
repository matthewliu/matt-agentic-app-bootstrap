"""Integration tests: copier update preserves user files and applies changes.

Verifies that after generating an app, modifying a template file, and running
`copier update`, user-modified files (.env, MEMORY.md) are preserved while
template changes are applied.
"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "templates" / "mini-app"
COPIER_BIN = str(Path(sys.executable).parent / "copier")


@pytest.fixture
def generated_app_with_state(tmp_path):
    """Generate an app and add user-created state files.

    Returns (app_dir, dst) where dst is the parent directory copier rendered into.
    """
    dst = tmp_path / "output"
    dst.mkdir()

    app_name = "update-test-app"
    result = subprocess.run(
        [
            COPIER_BIN, "copy", str(TEMPLATE_DIR), str(dst),
            "--trust", "--skip-tasks", "--defaults",
            "--data", f"app_name={app_name}",
            "--data", "include_frontend=false",
            "--data", "auth_provider=google",
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, f"copier copy failed: {result.stderr}"

    app_dir = dst / app_name

    # Simulate user-created files that should survive copier update
    env_file = app_dir / ".env"
    env_file.write_text(
        "DATABASE_URL=postgresql+asyncpg://user:pass@localhost/mydb\n"
        "GOOGLE_CLIENT_ID=fixture-client-id\n"
        "GOOGLE_CLIENT_SECRET=fixture-client-secret\n"
        "CORS_ORIGINS=http://localhost:3000\n"
    )

    memory_dir = app_dir / ".claude" / "memory"
    memory_dir.mkdir(parents=True, exist_ok=True)
    memory_file = memory_dir / "MEMORY.md"
    memory_file.write_text(
        "# Memory: update-test-app\n\n"
        "## Architecture Decisions\n"
        "- Using Redis for caching (added by user)\n\n"
        "## Debugging Notes\n"
        "- The auth middleware needs certifi for SSL on macOS\n"
    )

    # Initialize git repo (copier update requires git)
    subprocess.run(
        ["git", "init", "--quiet"],
        cwd=str(app_dir), check=True, timeout=10,
    )
    subprocess.run(
        ["git", "add", "-A"],
        cwd=str(app_dir), check=True, timeout=10,
    )
    subprocess.run(
        ["git", "commit", "-m", "Initial commit", "--quiet"],
        cwd=str(app_dir), check=True, timeout=10,
        env={
            **dict(__import__("os").environ),
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        },
    )

    return app_dir, dst


class TestCopierUpdate:
    """Verify copier update works correctly on generated apps."""

    def test_env_file_preserved_after_update(self, generated_app_with_state):
        """User's .env file should survive copier update (via _skip_if_exists)."""
        app_dir, dst = generated_app_with_state

        # Read .env before update
        env_before = (app_dir / ".env").read_text()
        assert "fixture-client-id" in env_before

        # Run copier update
        subprocess.run(
            [
                COPIER_BIN, "update", str(app_dir),
                "--trust", "--skip-tasks", "--defaults",
            ],
            capture_output=True, text=True, timeout=60,
        )
        # copier update may return non-zero if there are no changes or
        # if it encounters conflicts — check that .env is preserved regardless
        env_after = (app_dir / ".env").read_text()
        assert "fixture-client-id" in env_after, (
            ".env was overwritten by copier update! Content after update:\n"
            + env_after
        )

    def test_memory_file_preserved_after_update(self, generated_app_with_state):
        """User's MEMORY.md should survive copier update (via _skip_if_exists)."""
        app_dir, dst = generated_app_with_state

        memory_file = app_dir / ".claude" / "memory" / "MEMORY.md"
        memory_before = memory_file.read_text()
        assert "Using Redis for caching" in memory_before

        # Run copier update
        subprocess.run(
            [
                COPIER_BIN, "update", str(app_dir),
                "--trust", "--skip-tasks", "--defaults",
            ],
            capture_output=True, text=True, timeout=60,
        )

        memory_after = memory_file.read_text()
        assert "Using Redis for caching" in memory_after, (
            "MEMORY.md was overwritten by copier update! Content after update:\n"
            + memory_after
        )

    def test_copier_answers_file_exists(self, generated_app_with_state):
        """Generated app should have .copier-answers.yml for update support."""
        app_dir, _ = generated_app_with_state
        answers_file = app_dir / ".copier-answers.yml"
        assert answers_file.exists(), ".copier-answers.yml missing — copier update won't work"

        content = answers_file.read_text()
        assert "update-test-app" in content, (
            "copier-answers.yml should contain the app_name"
        )

    def test_generated_app_still_valid_after_update(self, generated_app_with_state):
        """After copier update, the app's Python files should still compile."""
        app_dir, _ = generated_app_with_state

        subprocess.run(
            [
                COPIER_BIN, "update", str(app_dir),
                "--trust", "--skip-tasks", "--defaults",
            ],
            capture_output=True, text=True, timeout=60,
        )

        # Verify all .py files still compile
        py_files = list(app_dir.rglob("*.py"))
        assert len(py_files) > 0, "No Python files found after update"

        for py_file in py_files:
            if ".venv" in str(py_file):
                continue
            result = subprocess.run(
                [sys.executable, "-m", "py_compile", str(py_file)],
                capture_output=True, text=True, timeout=10,
            )
            assert result.returncode == 0, (
                f"Python file failed to compile after update: {py_file}\n"
                f"{result.stderr}"
            )


# ---------------------------------------------------------------------------
# deploy_target added after an app was generated (KTD4)
# ---------------------------------------------------------------------------

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def _git(cwd, *args):
    import os

    subprocess.run(
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, timeout=30,
        env={**os.environ, **_GIT_ENV},
    )


def _make_baseline(template_repo: Path) -> None:
    """Turn a copy of the current template into the pre-deploy_target baseline.

    Drops the deploy_target question, un-gates railway.json, and removes the
    Render-only files, so the baseline renders what the template rendered
    before deploy_target existed.
    """
    import yaml

    cfg_path = template_repo / "copier.yml"
    cfg = yaml.safe_load(cfg_path.read_text())
    cfg.pop("deploy_target")
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))

    app_tpl = template_repo / "template" / "{{ app_name }}"
    for path in app_tpl.rglob("*deploy_target*"):
        if "railway.json" in path.name:
            path.rename(path.with_name("railway.json.jinja"))
        else:
            path.unlink()


def test_update_without_deploy_target_answer_keeps_railway(tmp_path):
    """An app whose answers file has no deploy_target keeps railway.json on
    update, gets no render.yaml, and keeps its local edit.

    The update runs from the destination parent with `-a <app>/...`. The
    template renders into a `{{ app_name }}/` subdirectory, so `copier update`
    run inside the app directory finds the answers but writes nothing: its
    diff paths carry the `<app>/` prefix. `_commit == "v2"` proves this
    update really applied.
    """
    import shutil

    import yaml

    template_repo = tmp_path / "template-repo"
    shutil.copytree(
        TEMPLATE_DIR, template_repo, ignore=shutil.ignore_patterns("__pycache__")
    )
    _make_baseline(template_repo)
    _git(template_repo, "init", "--quiet")
    _git(template_repo, "add", "-A")
    _git(template_repo, "commit", "--quiet", "-m", "baseline")
    _git(template_repo, "tag", "v1")

    dst = tmp_path / "output"
    dst.mkdir()
    app_name = "update-target-app"
    copy = subprocess.run(
        [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "v1",
            "--data", f"app_name={app_name}",
            "--data", "include_frontend=false",
            "--data", "auth_provider=google",
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert copy.returncode == 0, copy.stderr
    app_dir = dst / app_name
    answers = yaml.safe_load((app_dir / ".copier-answers.yml").read_text())
    assert "deploy_target" not in answers
    assert (app_dir / "railway.json").exists()

    readme = app_dir / "README.md"
    readme.write_text(readme.read_text() + "\nLocal edit that must survive.\n")
    _git(dst, "init", "--quiet")
    _git(dst, "add", "-A")
    _git(dst, "commit", "--quiet", "-m", "app with local edit")

    # Publish the current template as v2.
    shutil.rmtree(template_repo / "template")
    shutil.copytree(
        TEMPLATE_DIR / "template", template_repo / "template",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy(TEMPLATE_DIR / "copier.yml", template_repo / "copier.yml")
    _git(template_repo, "add", "-A")
    _git(template_repo, "commit", "--quiet", "-m", "add deploy_target")
    _git(template_repo, "tag", "v2")

    update = subprocess.run(
        [
            COPIER_BIN, "update", str(dst),
            "-a", f"{app_name}/.copier-answers.yml",
            "--trust", "--skip-tasks", "--defaults",
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert update.returncode == 0, update.stderr

    answers = yaml.safe_load((app_dir / ".copier-answers.yml").read_text())
    assert answers["_commit"] == "v2"
    assert answers["deploy_target"] == "railway"
    assert (app_dir / "railway.json").exists()
    assert not (app_dir / "render.yaml").exists()
    assert not (app_dir / "tests" / "unit" / "test_render_blueprint.py").exists()
    assert "Local edit that must survive." in readme.read_text()


def _publish(template_repo, tag):
    _git(template_repo, "add", "-A")
    _git(template_repo, "commit", "--quiet", "-m", tag)
    _git(template_repo, "tag", tag)


def _update_from_parent(dst, app_name, *extra_args):
    return subprocess.run(
        [
            COPIER_BIN, "update", str(dst),
            "-a", f"{app_name}/.copier-answers.yml",
            "--trust", "--skip-tasks", "--defaults",
            *extra_args,
        ],
        capture_output=True, text=True, timeout=120,
    )


def test_update_creates_product_md_once_and_keeps_owner_text(tmp_path):
    """`copier update` adds PRODUCT.md to an old app, then never overwrites it.

    v1 is the template without PRODUCT.md (an app made before it existed).
    v2 adds it. v3 changes both PRODUCT.md and README.md. The owner's
    PRODUCT.md text must stay byte-identical through v3, while the README
    change still applies, so the update really ran. Without the
    `_skip_if_exists` entry, v3 merges the template change into the owner's
    file and this test fails.
    """
    import shutil

    import yaml

    template_repo = tmp_path / "template-repo"
    shutil.copytree(
        TEMPLATE_DIR, template_repo, ignore=shutil.ignore_patterns("__pycache__")
    )
    app_tpl = template_repo / "template" / "{{ app_name }}"
    product_tpl = app_tpl / "PRODUCT.md.jinja"
    product_source = product_tpl.read_text()
    product_tpl.unlink()
    _git(template_repo, "init", "--quiet")
    _publish(template_repo, "v1")

    dst = tmp_path / "output"
    dst.mkdir()
    app_name = "product-update-app"
    copy = subprocess.run(
        [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "v1",
            "--data", f"app_name={app_name}",
            "--data", "include_frontend=false",
            "--data", "auth_provider=google",
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert copy.returncode == 0, copy.stderr
    app_dir = dst / app_name
    product = app_dir / "PRODUCT.md"
    assert not product.exists()
    _git(dst, "init", "--quiet")
    _git(dst, "add", "-A")
    _git(dst, "commit", "--quiet", "-m", "app from v1")

    product_tpl.write_text(product_source)
    _publish(template_repo, "v2")
    update = _update_from_parent(dst, app_name)
    assert update.returncode == 0, update.stderr
    assert product.read_text().startswith(f"# {app_name}: product\n")

    owner_text = "# Owner answers\n\nThis app tracks bird sightings for one family.\n"
    product.write_text(owner_text)
    _git(dst, "add", "-A")
    _git(dst, "commit", "--quiet", "-m", "owner fills in PRODUCT.md")

    product_tpl.write_text(product_source + "\n## Template line added in v3\n")
    readme_tpl = app_tpl / "README.md.jinja"
    readme_tpl.write_text(readme_tpl.read_text() + "\nREADME line added in v3.\n")
    _publish(template_repo, "v3")
    update = _update_from_parent(dst, app_name)
    assert update.returncode == 0, update.stderr

    answers = yaml.safe_load((app_dir / ".copier-answers.yml").read_text())
    assert answers["_commit"] == "v3"
    assert "README line added in v3." in (app_dir / "README.md").read_text()
    assert product.read_text() == owner_text


@pytest.mark.parametrize(
    ("started_with_toml", "opt_in"),
    [(False, False), (False, True), (True, False)],
)
def test_settings_source_survives_template_updates(tmp_path, started_with_toml, opt_in):
    import shutil

    import yaml

    template_repo = tmp_path / "template"
    shutil.copytree(TEMPLATE_DIR, template_repo, ignore=shutil.ignore_patterns("__pycache__"))
    _git(template_repo, "init", "--quiet")
    _publish(template_repo, "v1")

    dst = tmp_path / "output"
    app_name = "config-update-app"
    result = subprocess.run(
        [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "v1",
            "--data", f"app_name={app_name}",
            "--data", "auth_provider=google",
            "--data", "deploy_target=render",
            "--data", "include_frontend=false",
            "--data", f"file_config={str(started_with_toml).lower()}",
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    app = dst / app_name
    answers = app / ".copier-answers.yml"
    deployed_config = app / "config/render.toml"
    if started_with_toml:
        with deployed_config.open("a") as handle:
            handle.write('auth_allowed_emails = "operator@example.com"\n')
    else:
        legacy_answers = yaml.safe_load(answers.read_text())
        legacy_answers.pop("file_config")
        answers.write_text(yaml.safe_dump(legacy_answers))
    local_secrets = app / ".env"
    local_secrets.write_text("GOOGLE_CLIENT_SECRET=unused-fixture\n")
    _git(dst, "init", "--quiet")
    _publish(dst, "app-v1")

    readme = template_repo / "template" / "{{ app_name }}" / "README.md.jinja"
    with readme.open("a") as handle:
        handle.write("\nTemplate update marker.\n")
    _publish(template_repo, "v2")
    extra_args = ("--data", "file_config=true") if opt_in else ()
    update = _update_from_parent(dst, app_name, *extra_args)

    assert update.returncode == 0, update.stderr
    saved = yaml.safe_load(answers.read_text())
    assert saved["_commit"] == "v2"
    assert saved["file_config"] is (started_with_toml or opt_in)
    assert "Template update marker." in (app / "README.md").read_text()
    assert local_secrets.read_text() == "GOOGLE_CLIENT_SECRET=unused-fixture\n"
    assert deployed_config.exists() is (started_with_toml or opt_in)
    if started_with_toml:
        assert 'auth_allowed_emails = "operator@example.com"' in deployed_config.read_text()


VITE_REFUSAL = "no longer has the Vite frontend"


@pytest.mark.parametrize("recorded", ["vite", None], ids=["recorded-vite", "no-answer"])
def test_copier_never_changes_an_old_vite_app(tmp_path, recorded):
    """An app made when the template still had Vite must stop, unchanged.

    v1 stands in for that template: the current template without the
    `frontend_framework` refusal, so it renders a `vite` answer. v2 is the
    current template. An app from before the question has no recorded
    answer, and the default (`vite`) must be refused too. `copier update`,
    `copier recopy`, and `copier copy --data-file` all stop with the
    validator message and leave every file of the app as it was.
    """
    import shutil

    import yaml

    template_repo = tmp_path / "template-repo"
    shutil.copytree(
        TEMPLATE_DIR, template_repo, ignore=shutil.ignore_patterns("__pycache__")
    )
    copier_yml = template_repo / "copier.yml"
    current = copier_yml.read_text()
    refusal = next(
        line for line in current.splitlines(keepends=True)
        if line.startswith("  validator:") and "frontend_framework == 'vite'" in line
    )
    copier_yml.write_text(current.replace(refusal, ""))
    _git(template_repo, "init", "--quiet")
    _publish(template_repo, "v1")

    dst = tmp_path / "output"
    dst.mkdir()
    app_name = "old-vite-app"
    copy = subprocess.run(
        [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "v1",
            "--data", f"app_name={app_name}",
            "--data", "include_frontend=true",
            "--data", "frontend_framework=vite",
            "--data", "auth_provider=google",
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert copy.returncode == 0, copy.stderr
    answers_path = dst / app_name / ".copier-answers.yml"
    answers = yaml.safe_load(answers_path.read_text())
    assert answers["frontend_framework"] == "vite"
    if recorded is None:
        del answers["frontend_framework"]
        answers_path.write_text(yaml.safe_dump(answers, sort_keys=False))
    _git(dst, "init", "--quiet")
    _git(dst, "add", "-A")
    _git(dst, "commit", "--quiet", "-m", "old Vite app")

    copier_yml.write_text(current)
    _publish(template_repo, "v2")

    _assert_every_rerender_stops(dst, template_repo, app_name, VITE_REFUSAL)


def _assert_every_rerender_stops(dst, template_repo, app_name, *messages):
    """`copier update`, `recopy`, and `copy --data-file` all stop with each of
    ``messages`` in the output and leave every file of the app as it was."""
    answers_arg = f"{app_name}/.copier-answers.yml"
    answers_path = dst / answers_arg
    commands = {
        "update": [COPIER_BIN, "update", str(dst), "-a", answers_arg],
        "recopy": [COPIER_BIN, "recopy", str(dst), "-a", answers_arg],
        "copy --data-file": [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--data-file", str(answers_path), "--overwrite",
        ],
    }
    for name, command in commands.items():
        result = subprocess.run(
            [*command, "--trust", "--skip-tasks", "--defaults"],
            capture_output=True, text=True, timeout=120,
        )
        assert result.returncode != 0, f"{name} did not stop:\n{result.stdout}"
        for message in messages:
            assert message in result.stdout + result.stderr, (name, message, result.stderr)
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=dst, capture_output=True, text=True, check=True,
        )
        assert status.stdout == "", f"{name} changed the app:\n{status.stdout}"


LOGTO_REFUSAL = "no longer has Logto sign-in"
VARIANT_REFUSAL = "no longer has the static-dashboard variant"


def _template_without_validators(tmp_path, *markers):
    """Copy the current template and drop every validator line that contains
    one of ``markers``. The copy stands in for the template an old app came
    from. Returns (template_repo, copier_yml, current copier.yml text)."""
    import shutil

    template_repo = tmp_path / "template-repo"
    shutil.copytree(
        TEMPLATE_DIR, template_repo, ignore=shutil.ignore_patterns("__pycache__")
    )
    copier_yml = template_repo / "copier.yml"
    current = copier_yml.read_text()
    old = current
    for marker in markers:
        lines = [
            x for x in current.splitlines(keepends=True)
            if x.startswith("  validator:") and marker in x
        ]
        assert lines, marker
        for line in lines:
            old = old.replace(line, "")
    copier_yml.write_text(old)
    return template_repo, copier_yml, current


@pytest.mark.parametrize(
    ("data", "drop_answer", "refused_by", "markers"),
    [
        # A Logto app that recorded its answer.
        ({"auth_provider": "logto"}, None, LOGTO_REFUSAL, ["auth_provider != 'google'"]),
        # An app from before the question: no answer, so the default (logto).
        ({"auth_provider": "logto"}, "auth_provider", LOGTO_REFUSAL,
         ["auth_provider != 'google'"]),
        # A static-dashboard Logto app. The auth_provider validator checks a
        # recorded static-dashboard variant first, so its message shows.
        ({"auth_provider": "logto", "variant": "static-dashboard"}, None, VARIANT_REFUSAL,
         ["auth_provider != 'google'", "variant == 'static-dashboard'"]),
        # A static-dashboard app with Google sign-in (a Render run could make
        # one). Copier drops a recorded answer that fails validation and uses
        # the default; the variant default `full` passes, so only the check in
        # the auth_provider validator stops it.
        ({"auth_provider": "google", "variant": "static-dashboard"}, None,
         VARIANT_REFUSAL, ["variant == 'static-dashboard'"]),
        # A Logto app with the Vite frontend. frontend_framework comes first in
        # copier.yml, so the Vite refusal stops it before the Logto one.
        ({"auth_provider": "logto", "include_frontend": "true",
          "frontend_framework": "vite"}, None, VITE_REFUSAL,
         ["auth_provider != 'google'", "frontend_framework == 'vite'"]),
    ],
    ids=["recorded-logto", "no-answer", "static-dashboard", "google-static-dashboard",
         "logto-and-vite"],
)
def test_copier_never_changes_an_old_logto_app(tmp_path, data, drop_answer, refused_by, markers):
    """An app made when the template still had Logto must stop, unchanged.

    v1 is the current template without the refusals in ``markers``, so it
    renders the old answers. v2 is the current template. The refusal names
    the logto-final tag (or, for Vite, says to create a new app).
    """
    import yaml

    template_repo, copier_yml, current = _template_without_validators(tmp_path, *markers)
    _git(template_repo, "init", "--quiet")
    _publish(template_repo, "v1")

    dst = tmp_path / "output"
    dst.mkdir()
    app_name = "old-logto-app"
    args = []
    for key, value in {"include_frontend": "false", **data}.items():
        args += ["--data", f"{key}={value}"]
    copy = subprocess.run(
        [
            COPIER_BIN, "copy", str(template_repo), str(dst),
            "--trust", "--skip-tasks", "--defaults", "--vcs-ref", "v1",
            "--data", f"app_name={app_name}", *args,
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert copy.returncode == 0, copy.stderr
    answers_path = dst / app_name / ".copier-answers.yml"
    answers = yaml.safe_load(answers_path.read_text())
    assert answers["auth_provider"] == data["auth_provider"]
    if drop_answer:
        del answers[drop_answer]
        answers_path.write_text(yaml.safe_dump(answers, sort_keys=False))
    _git(dst, "init", "--quiet")
    _git(dst, "add", "-A")
    _git(dst, "commit", "--quiet", "-m", "old Logto app")

    copier_yml.write_text(current)
    _publish(template_repo, "v2")

    tag = ["logto-final"] if refused_by != VITE_REFUSAL else []
    _assert_every_rerender_stops(dst, template_repo, app_name, refused_by, *tag)
