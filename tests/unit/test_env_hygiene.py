"""Tests for repo hygiene: agentic-core needs no settings file."""

from pathlib import Path


REPO_ROOT = Path(__file__).parent.parent.parent


class TestNoSettingsFile:
    """D10: the CLI reads no ``.env``, so the checkout ships no ``.env.example``
    that would suggest one."""

    def test_root_env_example_is_gone(self):
        assert not (REPO_ROOT / ".env.example").exists()

    def test_verify_logto_scripts_are_gone(self):
        assert not (REPO_ROOT / "scripts" / "verify-logto").exists()


class TestGitignore:
    """Verify .gitignore covers .env at root."""

    def test_gitignore_covers_env(self):
        gitignore = REPO_ROOT / ".gitignore"
        content = gitignore.read_text()
        # .env should be in gitignore (either as '.env' or '*.env' or similar)
        lines = [line.strip() for line in content.splitlines() if not line.startswith("#")]
        assert ".env" in lines, ".gitignore should contain .env"
