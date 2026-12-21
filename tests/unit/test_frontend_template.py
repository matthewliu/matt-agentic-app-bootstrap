"""Tests for conditional frontend template rendering.

The Expo client has its own tests (test_expo_client_template.py). These
check what every frontend choice shares, and that the removed Vite frontend
stays refused.
"""

import pytest


class TestFrontendConditional:
    """Test that the frontend is included/excluded based on include_frontend."""

    def test_no_frontend_folders_when_disabled(self, copier_copy):
        """No client/ and no Vite frontend/ when include_frontend=false."""
        result_dir = copier_copy(include_frontend=False)
        assert not (result_dir / "client").exists()
        assert not (result_dir / "frontend").exists()

    def test_frontend_is_the_expo_client(self, copier_copy):
        """An app with a frontend gets client/ and never frontend/."""
        result_dir = copier_copy(
            include_frontend=True, frontend_framework="expo", auth_provider="google"
        )
        assert (result_dir / "client").is_dir()
        assert not (result_dir / "frontend").exists()


class TestViteIsRefused:
    """Copier stops on a Vite answer, so an old Vite app never changes silently.

    Apps made before the ``frontend_framework`` question have no recorded
    answer and get the ``vite`` default. ``copier update``, ``recopy``, and
    ``copy --data-file`` all run this validator.
    """

    @pytest.mark.parametrize("answers", [
        {"frontend_framework": "vite", "auth_provider": "logto"},
        {"frontend_framework": "vite", "auth_provider": "google"},
        # No recorded answer: the default is vite.
        {"frontend_framework": None, "auth_provider": "logto"},
    ])
    def test_vite_answer_is_refused(self, copier_copy, answers):
        with pytest.raises(RuntimeError) as failure:
            copier_copy(include_frontend=True, **answers)
        assert "no longer has the Vite frontend" in str(failure.value)

    def test_vite_default_is_ignored_without_a_frontend(self, copier_copy):
        """The question is not asked without a frontend, so its default passes."""
        result_dir = copier_copy(include_frontend=False, auth_provider="logto")
        assert (result_dir / "app" / "main.py").is_file()


class TestAuthNotConfiguredBackendTest:
    """The generated app ships a test for the no-auth lockout."""

    def test_generated_test_exists(self, copier_copy):
        result_dir = copier_copy(include_frontend=False)
        path = result_dir / "tests" / "integration" / "test_auth_not_configured.py"
        assert path.exists()
        content = path.read_text()
        assert "auth_not_configured" in content
        assert "{{" not in content
