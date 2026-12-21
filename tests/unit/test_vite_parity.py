"""R6: a Vite app made on this branch matches one made at the baseline.

Expo-specific changes must not change Vite apps. Shared Google backend
changes such as analytics become part of the baseline. This test renders a
Google Vite app from the current template and from ``VITE_PARITY_BASE``
(read with ``git archive``) and compares every file.

The only allowed difference is in the answers file: its ``_commit`` and
``_src_path`` lines name different sources.

The baseline commit must be in the local git history. When the repository
variable ``VITE_PARITY_REQUIRED`` is ``1``, CI fetches it
(`.github/workflows/ci.yml`) and sets ``VITE_PARITY_REQUIRED=1``, so a
missing baseline fails there. Elsewhere, for example in a copy of the repo
without this history, the test skips. Move ``VITE_PARITY_BASE`` and the CI
fetch together, and only when the branch moves to a new base.
"""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest
from copier import run_copy

from tests.conftest import REPO_ROOT

# Full commit ID: CI fetches the same value by ID.
VITE_PARITY_BASE = "aa1b6f0f5a1a02d302a150404149e64600d2f5d0"
ANSWERS_FILE = ".copier-answers.yml"
# Lines of the answers file that differ by design.
ANSWER_LINES_ALLOWED_TO_DIFFER = ("_commit:", "_src_path:")

GOOGLE_VITE_CASES = {
    "render-file-config": {"deploy_target": "render", "file_config": True},
    "railway-env-config": {"deploy_target": "railway", "file_config": False},
    # Not Google Vite, but the shared files they render changed too.
    "logto-vite": {"auth_provider": "logto", "deploy_target": "railway", "file_config": False},
    "google-no-frontend": {
        "include_frontend": False, "deploy_target": "render", "file_config": True,
    },
}


def _baseline_template(tmp_path: Path) -> Path:
    found = subprocess.run(
        ["git", "cat-file", "-e", f"{VITE_PARITY_BASE}^{{commit}}"],
        cwd=REPO_ROOT, capture_output=True,
    )
    if found.returncode != 0:
        message = f"baseline commit {VITE_PARITY_BASE} is not in the local git history"
        if os.environ.get("VITE_PARITY_REQUIRED") == "1":
            pytest.fail(message + "; fetch it (see .github/workflows/ci.yml)")
        pytest.skip(message)
    archive = subprocess.run(
        ["git", "archive", VITE_PARITY_BASE, "templates/mini-app"],
        cwd=REPO_ROOT, capture_output=True, check=True,
    ).stdout
    target = tmp_path / "baseline"
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")
    return target / "templates" / "mini-app"


def _render(template_dir: Path, dst: Path, extra: dict) -> Path:
    data = {
        "app_name": "parity-app",
        "app_description": "Parity check",
        "github_user": "testuser",
        "include_frontend": True,
        "auth_provider": "google",
        "with_db": True,
        "frontend_framework": "vite",
        **extra,
    }
    run_copy(
        src_path=str(template_dir),
        dst_path=dst,
        data=data,
        defaults=True,
        unsafe=True,
        skip_tasks=True,
        quiet=True,
    )
    return dst / "parity-app"


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _answers_without_allowed_lines(content: bytes) -> list[str]:
    return [
        line for line in content.decode().splitlines()
        if not line.startswith(ANSWER_LINES_ALLOWED_TO_DIFFER)
    ]


def test_ci_fetches_the_same_baseline():
    """A moved baseline needs the CI fetch moved with it. Both the fetch and
    the required flag apply only when the repository variable
    VITE_PARITY_REQUIRED is 1. A copy with its own history leaves it unset:
    it does not have the baseline commit. The gate names no repository, so
    a public copy shows no private name."""
    import yaml

    workflow_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "github.repository" not in workflow_text
    workflow = yaml.safe_load(workflow_text)
    steps = workflow["jobs"]["test"]["steps"]
    canonical = "vars.VITE_PARITY_REQUIRED == '1'"

    fetch = next(s for s in steps if s.get("name") == "Fetch the Vite parity baseline")
    assert fetch["run"] == f"git fetch --no-tags --depth=1 origin {VITE_PARITY_BASE}"
    assert fetch["if"] == canonical
    pytest_step = next(s for s in steps if s.get("name") == "pytest")
    assert pytest_step["env"]["VITE_PARITY_REQUIRED"] == f"${{{{ {canonical} && '1' || '' }}}}"
    # Without the variable the test skips; CI says so instead of staying silent.
    warning = next(s for s in steps if s.get("name") == "Warn that the Vite parity test will skip")
    assert warning["if"] == "vars.VITE_PARITY_REQUIRED != '1'"
    assert warning["run"].startswith('echo "::warning::')


def test_an_answer_file_without_the_question_keeps_vite(tmp_path):
    """AE3: `copier update` on an older app replays its recorded answers.
    Those answers have no `frontend_framework`, so the app must keep Vite."""
    data = {
        "app_name": "older-app",
        "app_description": "Made before the Expo option",
        "github_user": "testuser",
        "include_frontend": True,
        "auth_provider": "google",
        "deploy_target": "render",
        "file_config": True,
    }
    run_copy(
        src_path=str(REPO_ROOT / "templates" / "mini-app"),
        dst_path=tmp_path,
        data=data,
        defaults=True,
        unsafe=True,
        skip_tasks=True,
        quiet=True,
    )
    app = tmp_path / "older-app"

    assert (app / "frontend" / "src" / "main.tsx").is_file()
    assert not (app / "client").exists()
    assert "frontend_framework: vite" in (app / ANSWERS_FILE).read_text()


@pytest.mark.parametrize("case", sorted(GOOGLE_VITE_CASES))
def test_google_vite_app_matches_the_baseline(tmp_path, case):
    extra = GOOGLE_VITE_CASES[case]
    baseline = _files(_render(_baseline_template(tmp_path), tmp_path / "old", extra))
    current = _files(
        _render(REPO_ROOT / "templates" / "mini-app", tmp_path / "new", extra)
    )

    # Guard against a render that silently produced nothing to compare.
    assert "app/main.py" in current
    if extra.get("include_frontend", True):
        assert "frontend/src/main.tsx" in current
    assert sorted(current) == sorted(baseline)
    changed = sorted(
        name for name in current
        if name != ANSWERS_FILE and current[name] != baseline[name]
    )
    assert changed == []
    assert _answers_without_allowed_lines(current[ANSWERS_FILE]) == (
        _answers_without_allowed_lines(baseline[ANSWERS_FILE])
    )
    if extra.get("include_frontend", True):
        # Copier asks this question only for an app with a frontend.
        assert "frontend_framework: vite" in current[ANSWERS_FILE].decode()
