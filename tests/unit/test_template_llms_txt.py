"""The template's GET /llms.txt route: rendered for backend apps, off by default."""

import pytest


@pytest.mark.parametrize("deploy_target", ["render", "railway"])
def test_backend_apps_get_the_route_and_its_test(copier_copy, deploy_target):
    app_dir = copier_copy(deploy_target=deploy_target)

    route = app_dir / "app" / "routes" / "llms_txt.py"
    assert route.is_file()
    assert (app_dir / "tests" / "integration" / "test_llms_txt.py").is_file()

    main = (app_dir / "app" / "main.py").read_text()
    assert "app.include_router(llms_txt.router)" in main

    config = (app_dir / "app" / "config.py").read_text()
    assert 'llms_txt_public_url: str = ""' in config
    assert "class LlmsTxtSettings" in config

    env = (app_dir / ".env.example").read_text()
    assert "\nLLMS_TXT_PUBLIC_URL=\n" in env


def test_frontend_catch_all_comes_after_the_route(copier_copy):
    app_dir = copier_copy(auth_provider="google", include_frontend=True)
    main = (app_dir / "app" / "main.py").read_text()
    route = main.index("app.include_router(llms_txt.router)")
    # web_client.mount adds the catch-all that serves client/dist.
    assert route < main.index("web_client.mount(app)")


def test_llms_txt_settings_never_load_the_shared_env_file(copier_copy):
    config = (copier_copy(auth_provider="google") / "app" / "config.py").read_text()
    block = config[config.index("class LlmsTxtSettings") : config.index("llms_txt_settings =")]
    assert '"env_file": ".env"' in block


def test_render_blueprint_does_not_set_it(copier_copy):
    # Private apps must not be asked for the value when the Blueprint is applied.
    app_dir = copier_copy(auth_provider="google", deploy_target="render")
    assert "LLMS_TXT" not in (app_dir / "render.yaml").read_text()


@pytest.mark.parametrize("deploy_target", ["render", "railway"])
def test_backend_docs_describe_it(copier_copy, deploy_target):
    app_dir = copier_copy(deploy_target=deploy_target)
    readme = (app_dir / "README.md").read_text()
    assert "\n\n## llms.txt (public apps only)\n\n" in readme
    assert "\n\n\n" not in readme
    agents = (app_dir / "AGENTS.md").read_text()
    assert agents.endswith("See the llms.txt section of `README.md`.\n")
