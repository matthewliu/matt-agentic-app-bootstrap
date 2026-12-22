"""Tests for template rendering with different variable combinations."""

import ast
import subprocess
from pathlib import Path


class TestRenderDefault:
    """Test rendering with default (no frontend) variables."""

    def test_auth_middleware_exists(self, copier_copy):
        """Generated app includes auth middleware."""
        result_dir = copier_copy(include_frontend=False)
        assert (result_dir / "app" / "auth" / "middleware.py").exists()

    def test_auth_middleware_compiles(self, copier_copy):
        """Generated auth middleware is valid Python."""
        result_dir = copier_copy(include_frontend=False)
        middleware = result_dir / "app" / "auth" / "middleware.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(middleware)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"middleware.py compile error: {result.stderr}"

    def test_auth_middleware_has_validate_token(self, copier_copy):
        """Generated middleware includes validate_token function."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "middleware.py").read_text()
        assert "async def validate_token" in content

    def test_auth_middleware_has_require_scope(self, copier_copy):
        """Generated middleware includes require_scope factory."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "middleware.py").read_text()
        assert "def require_scope" in content

    def test_auth_middleware_never_accepts_a_jwt(self, copier_copy):
        """Agents use agent keys only; the Logto JWT path was removed."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "middleware.py").read_text()
        assert "ES384" not in content
        assert "jwks" not in content.lower()

    def test_db_engine_exists(self, copier_copy):
        """Generated app includes db engine."""
        result_dir = copier_copy(include_frontend=False)
        assert (result_dir / "app" / "db" / "engine.py").exists()

    def test_db_engine_compiles(self, copier_copy):
        """Generated db engine is valid Python."""
        result_dir = copier_copy(include_frontend=False)
        engine = result_dir / "app" / "db" / "engine.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(engine)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"engine.py compile error: {result.stderr}"

    def test_db_engine_has_get_db(self, copier_copy):
        """Generated engine includes get_db dependency."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "db" / "engine.py").read_text()
        assert "async def get_db" in content

    def test_db_models_exists(self, copier_copy):
        """Generated app includes db models."""
        result_dir = copier_copy(include_frontend=False)
        assert (result_dir / "app" / "db" / "models.py").exists()

    def test_db_models_compiles(self, copier_copy):
        """Generated db models is valid Python."""
        result_dir = copier_copy(include_frontend=False)
        models = result_dir / "app" / "db" / "models.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(models)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"models.py compile error: {result.stderr}"

    def test_db_models_have_no_sample_table(self, copier_copy):
        """Generated models have the profile table and no sample Item table."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "db" / "models.py").read_text()
        assert "class UserProfile" in content
        assert "class Item" not in content

    def test_alembic_ini_exists(self, copier_copy):
        """Generated app includes alembic.ini."""
        result_dir = copier_copy(include_frontend=False)
        assert (result_dir / "app" / "db" / "migrations" / "alembic.ini").exists()

    def test_alembic_env_exists(self, copier_copy):
        """Generated app includes alembic env.py."""
        result_dir = copier_copy(include_frontend=False)
        assert (result_dir / "app" / "db" / "migrations" / "env.py").exists()

    def test_alembic_env_compiles(self, copier_copy):
        """Generated alembic env.py is valid Python."""
        result_dir = copier_copy(include_frontend=False)
        env_py = result_dir / "app" / "db" / "migrations" / "env.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(env_py)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"env.py compile error: {result.stderr}"

    def test_initial_migration_exists(self, copier_copy):
        """Generated app includes initial migration."""
        result_dir = copier_copy(include_frontend=False)
        migration = result_dir / "app" / "db" / "migrations" / "versions" / "001_initial.py"
        assert migration.exists()

    def test_initial_migration_compiles(self, copier_copy):
        """Generated initial migration is valid Python."""
        result_dir = copier_copy(include_frontend=False)
        migration = result_dir / "app" / "db" / "migrations" / "versions" / "001_initial.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(migration)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"001_initial.py compile error: {result.stderr}"

    def test_initial_migration_creates_only_the_profile_table(self, copier_copy):
        """Initial migration creates user_profiles and never creates or drops items."""
        result_dir = copier_copy(include_frontend=False)
        migration = result_dir / "app" / "db" / "migrations" / "versions" / "001_initial.py"
        content = migration.read_text()
        assert '"user_profiles"' in content
        assert '"items"' not in content
        assert "def upgrade" in content
        assert "def downgrade" in content

    def test_no_jinja_remnants_all_files(self, copier_copy):
        """No Jinja2 syntax remnants in any generated file."""
        result_dir = copier_copy(include_frontend=False)
        for f in result_dir.rglob("*"):
            if f.is_file() and f.suffix in (".py", ".ini", ".yml", ".yaml"):
                content = f.read_text()
                assert "{{" not in content, f"Jinja remnant in {f.relative_to(result_dir)}"
                assert "{%" not in content, f"Jinja remnant in {f.relative_to(result_dir)}"

    def test_auth_middleware_reads_settings_not_environ(self, copier_copy):
        """Auth middleware reads its config from the settings object, not os.environ."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "middleware.py").read_text()
        assert "auth_settings." in content
        assert "os.environ" not in content
        assert "logto" not in content.lower()


class TestNoSampleResource:
    """A new app has `/api/me` and the "Add a resource" guide, not a sample resource."""

    def test_no_items_files(self, copier_copy):
        result_dir = copier_copy(include_frontend=False)
        for path in (
            "app/routes/items.py",
            "app/models/item.py",
            "app/services/item_service.py",
            "app/cli/commands/items.py",
            "tests/integration/test_items_api.py",
            "tests/unit/test_item_service.py",
        ):
            assert not (result_dir / path).exists(), path

    def test_me_router_compiles(self, copier_copy):
        result_dir = copier_copy(include_frontend=False)
        me_py = result_dir / "app" / "routes" / "me.py"
        result = subprocess.run(
            ["python3", "-m", "py_compile", str(me_py)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"me.py compile error: {result.stderr}"

    def test_me_routes_take_the_user_from_sign_in(self, copier_copy):
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "routes" / "me.py").read_text()
        assert '@router.get("/me"' in content
        assert '@router.patch("/me"' in content
        assert 'operation_id="me_get"' in content
        assert 'operation_id="me_update"' in content
        assert content.count("Depends(get_or_create_user_profile)") == 2
        main = (result_dir / "app" / "main.py").read_text()
        assert 'app.include_router(me.router, prefix="/api")' in main

    def test_new_expo_app_lists_only_the_profile_routes_for_the_phone_app(self, copier_copy):
        """A new app opens exactly /api/me to the phone app's credential.

        The generated app's own test checks only that these two stay listed,
        because a recipe may add handlers. Widening the default is a security change.
        """
        result_dir = copier_copy(include_frontend=True)
        tree = ast.parse((result_dir / "app" / "auth" / "mobile.py").read_text())
        listed = next(
            node.value for node in tree.body
            if isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "NATIVE_APP_OPERATIONS" for t in node.targets)
        )
        assert ast.literal_eval(listed.args[0]) == {
            "app.routes.me:get_me",
            "app.routes.me:update_me",
        }

    def test_copier_update_warns_before_it_removes_items_code(self):
        """`copier update` deletes an old app's Items code, even edited files."""
        import yaml

        cfg = yaml.safe_load(
            (Path(__file__).parents[2] / "templates" / "mini-app" / "copier.yml").read_text()
        )
        before = cfg["_message_before_update"]
        after = cfg["_message_after_update"]
        assert "REMOVES the Items code" in before
        assert "rows stay in the database" in before
        for path in ("app/routes/items.py", "app/models/item.py",
                     "app/services/item_service.py", "app/cli/commands/items.py",
                     "tests/integration/test_items_api.py", "tests/unit/test_item_service.py",
                     # The old 001 creates `items` on a new database.
                     "app/db/migrations/versions/001_initial.py",
                     # Expo apps: the Items screen and its type.
                     '"client/src/app/(app)/home.tsx"', "shared/src/types/api.ts"):
            assert path in after, path
        assert "git checkout HEAD --" in after
        for event in ("items_listed", "item_created", "item_updated", "item_deleted"):
            assert event in after, event

    def test_add_a_resource_guide_ships_and_matches_the_repo_copy(self, copier_copy):
        result_dir = copier_copy(include_frontend=False)
        shipped = (result_dir / "docs" / "add-a-resource.md").read_text()
        repo_copy = (Path(__file__).parents[2] / "docs" / "add-a-resource.md").read_text()
        assert shipped == repo_copy
        assert len(shipped.splitlines()) < 60
        for term in ("operation_id", "selectinload", "user_id", "NATIVE_APP_OPERATIONS",
                     "missing_scope", "if writes:",
                     "alembic -c app/db/migrations/alembic.ini heads",
                     "confirmation_required"):
            assert term in shipped, term


class TestUserProfileTemplate:
    """Tests for UserProfile-related template files."""

    def test_user_profile_orm_model(self, copier_copy):
        """models.py contains UserProfile with correct fields."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "db" / "models.py").read_text()
        assert "class UserProfile(Base)" in content
        assert "user_id" in content
        assert "timezone" in content
        assert "created_at" in content
        assert "updated_at" in content
        # No seed_version field
        assert "seed_version" not in content

    def test_user_profile_pydantic_schemas(self, copier_copy):
        """user_profile.py has Pydantic schemas."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "models" / "user_profile.py").read_text()
        assert "class UserProfileResponse(BaseModel)" in content
        assert "class UserProfileUpdate(BaseModel)" in content
        assert "zoneinfo.ZoneInfo" in content

    def test_dependencies_exists(self, copier_copy):
        """dependencies.py exists with get_or_create_user_profile."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "dependencies.py").read_text()
        assert "get_or_create_user_profile" in content
        assert "X-Timezone" not in content or "x_timezone" in content

    def test_user_profile_service_exists(self, copier_copy):
        """user_profile_service.py exists with IntegrityError handling."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "services" / "user_profile_service.py").read_text()
        assert "IntegrityError" in content
        assert "get_or_create_profile" in content

    def test_middleware_has_get_current_user_id(self, copier_copy):
        """middleware.py has get_current_user_id helper."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "auth" / "middleware.py").read_text()
        assert "def get_current_user_id" in content
        assert 'claims["sub"]' in content

    def test_migration_has_user_profiles(self, copier_copy):
        """Initial migration creates user_profiles table."""
        result_dir = copier_copy(include_frontend=False)
        migration = (
            result_dir / "app" / "db" / "migrations" / "versions" / "001_initial.py"
        )
        content = migration.read_text()
        assert '"user_profiles"' in content
        assert '"user_id"' in content

    def test_main_has_x_timezone_cors(self, copier_copy):
        """main.py allows X-Timezone in CORS headers."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "main.py").read_text()
        assert "X-Timezone" in content

    def test_backend_only_app_includes_request_logging(self, copier_copy):
        """The app installs request logging and renders its implementation."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "main.py").read_text()
        assert "app.add_middleware(RequestLoggingMiddleware)" in content
        assert (result_dir / "app" / "request_logging.py").is_file()
        assert not (result_dir / "app" / "routes" / "analytics.py").exists()


class TestFrontendScaffold:
    """The Expo client (`client/`) is checked in test_expo_client_template.py
    and by the generated app's own client tests. The Vite frontend was removed."""

    def test_no_frontend_excludes_frontend_files(self, copier_copy):
        """include_frontend=false excludes all frontend files."""
        result_dir = copier_copy(include_frontend=False)
        assert not (result_dir / "client").exists()
        assert not (result_dir / "frontend").exists()
        # Backend files should still exist
        assert (result_dir / "app" / "auth" / "dependencies.py").exists()
        assert (result_dir / "app" / "services" / "user_profile_service.py").exists()


class TestSpaRouting:
    """The web build is served by app/web_client.py. The generated app's
    tests/integration/test_web_client.py checks its behavior."""

    def test_web_client_is_the_router_fallback(self, copier_copy):
        """web_client.mount sets the router fallback; it adds no catch-all route."""
        result_dir = copier_copy(include_frontend=True)
        main = (result_dir / "app" / "main.py").read_text()
        assert "web_client.mount(app)" in main
        assert "/{path:path}" not in main
        client = (result_dir / "app" / "web_client.py").read_text()
        assert "app.router.default = serve_web_client" in client

    def test_spa_path_traversal_protection(self, copier_copy):
        """web_client.py has a resolve() + is_relative_to() path containment check."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "app" / "web_client.py").read_text()
        assert ".resolve()" in content
        assert "is_relative_to(" in content

    def test_no_staticfiles_html_true(self, copier_copy):
        """No StaticFiles(html=True) mount at the root."""
        result_dir = copier_copy(include_frontend=True)
        for name in ("main.py", "web_client.py"):
            assert "html=True" not in (result_dir / "app" / name).read_text()

    def test_bundle_mount_conditional(self, copier_copy):
        """web_client.py mounts /_expo only when the export folder exists."""
        result_dir = copier_copy(include_frontend=True)
        content = (result_dir / "app" / "web_client.py").read_text()
        assert '(root / "_expo").is_dir()' in content
        assert 'app.mount("/_expo"' in content

    def test_no_spa_routes_without_frontend(self, copier_copy):
        """When include_frontend=false, nothing serves a web build."""
        result_dir = copier_copy(include_frontend=False)
        content = (result_dir / "app" / "main.py").read_text()
        assert "web_client" not in content
        assert "/{path:path}" not in content
        assert not (result_dir / "app" / "web_client.py").exists()
