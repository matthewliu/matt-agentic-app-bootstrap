# Agentic App Bootstrap

Bootstrap an app with built-in access for people and AI agents. One command generates FastAPI, Postgres, and an Expo frontend that runs as a website and as iOS and Android apps from one codebase. The website, the phone app, the command-line interface (CLI), and the Model Context Protocol (MCP) server all use the same API.

The default command validates `render.yaml`, the Render Blueprint, and pushes the scaffold to a private GitHub repo. Apply the Blueprint in Render to deploy the app for the first time. Set up Google sign-in to unlock protected routes.

## What you need

| Goal | What to install or set up |
| --- | --- |
| Run a local preview | Install Git and Python 3.12 or newer. Use Docker for local Postgres. Add Node.js and pnpm for the frontend. Add Xcode or Android Studio only to run the phone app. Start with the [local quick start](#quick-start-on-your-computer). |
| Host on Render | Create GitHub and Render accounts. Install and sign in to both CLIs if you use the hosted Bootstrap command. Then review and apply the Blueprint in Render. See [Render setup](#create-an-app-with-github-and-render). |
| Enable Google sign-in | After Render gives you the app URL, create a Google OAuth client for that URL. See [Google sign-in](#set-up-google-sign-in). |
| Enable web analytics | For a new Umami instance, we recommend [hosting it in its own Render project](docs/umami-setup.md#host-umami-on-render). You can try it on Render's free plans. Free Render Postgres expires after 30 days. Set a website ID to enable the app's built-in tracker. |

## Let your agent set it up

Give this repo link to a coding agent with terminal access on your computer. Paste this prompt. The agent can run the commands for you.

> Read the README for Agentic App Bootstrap. Ask for my app name and the folder where I keep my projects if I have not given them. Check my tools. Follow the local bootstrap steps below. Run the commands for me and show me the running app. Ask me before creating a GitHub repo, setting up sign-in, or deploying.

### Local bootstrap steps for coding agents

1. Confirm the app name and the parent folder. Use a name like `my-first-app`. Check that the target folder is unused. Ask for a different name or folder if the target already exists.
2. Check Git and Python before you install Bootstrap. Check Docker Compose and confirm Docker is running before you start Postgres. Check Node.js and pnpm if you will start the frontend. Use the [tool guide](docs/beginner-guide.md#install-the-tools) for missing tools.
3. Install Bootstrap with [Install once](#install-once). Clone the repo URL the user gave you, or use their existing checkout. Run the following command from that folder. Replace the example name and parent folder with the user's choices.

   ```bash
   .venv/bin/agentic-app-bootstrap --json create-app my-first-app \
     --scaffolded-by agent --no-github --no-deploy --output-dir "$HOME/Apps"
   ```

4. Check that the command succeeded. Open the new app's folder and read its `README.md` and `AGENTS.md`. Follow [Run the app](#run-the-app) with the correct folder and app name. Start Postgres, run the database migrations, and start the API. Start the frontend if the app includes one.
5. Check `http://localhost:8000/health` for HTTP 200. Open `http://localhost:8081` if you started the frontend (`http://localhost:5173` for a `--frontend vite` app). Give the user the app path and the URLs that work. If a step fails, say what failed and what you need from the user.

The local command skips GitHub and hosting. The preview works before Google sign-in is set up. After the user approves hosting, follow [Deploy an app you already created](#deploy-an-app-you-already-created). Let the user complete sign-in through the provider's browser or app.

## Quick start on your computer

Use Git and Python 3.12 or newer to create the scaffold. Start Docker to run Postgres. Install Node.js 26 LTS and pnpm if you want the frontend. On Windows, run these commands in [WSL](https://learn.microsoft.com/windows/wsl/install). The [beginner guide](docs/beginner-guide.md#install-the-tools) has setup steps.

New apps use Python 3.15 in Docker and CI, FastAPI 0.168.3 or newer, and Postgres 19 for local development and new Render databases. Use Python 3.15 for the local app if available. The package still accepts Python 3.12 or newer.

### Install once

```bash
mkdir -p ~/Apps && cd ~/Apps
git clone https://github.com/matthewliu/matt-agentic-app-bootstrap.git agentic-app-bootstrap
cd agentic-app-bootstrap
python3 -m venv .venv
.venv/bin/pip install -e .
```

If you installed the old `agentic-core` package, pull the new code. Run these commands in the bootstrap folder. The new package installs both the `agentic-app-bootstrap` command and the `agentic-core` alias.

```bash
.venv/bin/pip uninstall -y agentic-core
.venv/bin/pip install -e .
```

If `python3` points to an older version, use `python3.15` or run `uv venv --python 3.15 --seed .venv`.

### Create an app

```bash
.venv/bin/agentic-app-bootstrap create-app my-first-app --no-github --no-deploy
```

The command writes the scaffold to `~/Apps/my-first-app` and skips GitHub and Render calls. Add `--no-frontend` if you only need the API, CLI, and MCP server. Add `--frontend vite` for a web-only Vite frontend instead of Expo.

### Run the app

```bash
cd ../my-first-app
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
test -f .env || cp .env.example .env
docker compose up -d --wait db
.venv/bin/my-first-app-migrate
.venv/bin/uvicorn app.main:app --reload --no-access-log
```

If port 5432 is in use, choose another host port in `compose.yaml` and set the same port in `DATABASE_URL` in `.env`.

Open http://localhost:8000/docs to see the API. If you included the frontend, start the Expo dev server in a second terminal.

```bash
cd ~/Apps/my-first-app
pnpm install
pnpm web
```

Open http://localhost:8081. The app shows "Sign-in is not configured" until you set up Google sign-in. The `/health` route works before sign-in. Protected routes return 503 `auth_not_configured`. For sign-in through the dev server, set `[auth].app_base_url` in `config/app.toml` to `http://localhost:8081`. A legacy Google app uses `APP_BASE_URL` in `.env`. Register `http://localhost:8081/auth/callback` with Google. See the [Google sign-in walkthrough](docs/google-oauth-walkthrough.md).

To run the iOS or Android app, follow "Run the iOS or Android app" in the generated app's README. The phone app must use the same address as the app base URL.

![Run an app on your computer: the browser and the iOS simulator or Android emulator both use the Expo dev server on port 8081, which forwards /api and /auth to FastAPI on port 8000; FastAPI uses Postgres in Docker on port 5432 and reads settings from the .env file.](docs/diagrams/local-dev-setup-expo.svg)

A `--frontend vite` app uses `pnpm -C frontend dev` and port 5173 instead. Its README has the steps.

Run `.venv/bin/pytest` from the generated app folder to test the backend. Run `pnpm test:client` to test the frontend on the web, iOS, and Android. The generated app's README has the commands for your app.

Once the web starter runs, [set up your design workflow](#change-how-an-app-looks).

## Create an app with GitHub and Render

### Before you run the hosted command

1. Create or sign in to your [GitHub account](https://github.com/signup) and [Render account](https://dashboard.render.com/register).
2. Install the [GitHub CLI](https://cli.github.com/) and the [Render CLI](https://render.com/docs/cli#setup) on the computer that runs Bootstrap.
3. Run `gh auth login` and `render login` if you need to sign in. If an agent runs the commands for you, complete the browser sign-in and approve access yourself.
4. Run `gh auth status` and `render whoami` to check your accounts. Run `render workspace current` to check the workspace. Use `render workspace set` if you need to switch.

The hosted Bootstrap command uses both CLIs. You can apply the Blueprint for [an app you already created](#deploy-an-app-you-already-created) in the Render dashboard.

### Generate the hosted app

Choose a new app name. Run the command from the Bootstrap checkout.

```bash
cd ~/Apps/agentic-app-bootstrap
.venv/bin/agentic-app-bootstrap create-app my-app --description "What the app does"
```

![What create-app does: agentic-app-bootstrap runs preflight, fills the template, validates render.yaml, creates the GitHub repo, and prints the result; then you apply the Blueprint, which creates paid resources, set the Google settings, and sign in.](docs/diagrams/create-app-flow.svg)

1. The command checks your GitHub and Render logins.
2. It creates the app folder and `render.yaml`.
3. It asks Render to validate `render.yaml`.
4. It creates a private GitHub repo and pushes the code. To use an organization, run `GITHUB_USER=my-org .venv/bin/agentic-app-bootstrap create-app my-app --description "..."`.
5. It prints a link to set up the Blueprint in Render.

### Start the first deploy in Render

1. Open the link from `create-app`, or select the repo under **New > Blueprint** in Render. If Render cannot see the repo, grant the Render GitHub App access to it.
2. Select the branch that contains `render.yaml`, usually `main`.
3. Review the web service, Postgres database, and cost.
4. Click **Deploy Blueprint** to start the first deploy.
5. Copy the service URL from Render.
6. Open the service URL followed by `/health`. Check that it returns HTTP 200.

Next, [set up Google sign-in](#set-up-google-sign-in). If you want analytics, [set up Umami](docs/umami-setup.md) after sign-in works. The Blueprint sets later code deploys to run after CI passes.

<details>
<summary>See the Render dashboard</summary>

![Render New menu with Blueprint selected](https://render.com/docs-assets/a858645e26837a5428b4dc43d8d288dc386b09d30f959ecbf3df1aea33bfd1f7/new-blueprint.png)

![Render reviews one database and one web service above the Deploy Blueprint button](https://render.com/docs-assets/601e037b80bab14242751b17d712652c286f26c6de01c3f7245f1d0afda83fd9/yaml-sync.png)

Screenshots from the [Render Blueprint guide](https://render.com/docs/infrastructure-as-code).

</details>

### Deploy an app you already created

1. Work in the existing app folder. If the app has no Git repo, run `git init -b main` there.
2. Check that Git ignores `.env` with `git check-ignore .env`. Review the files before you commit.
3. Confirm the GitHub account or organization with the user. Push the app to a private GitHub repo after the user approves it.
4. Follow [Start the first deploy in Render](#start-the-first-deploy-in-render) with that repo.

See the [Render Blueprint guide](https://render.com/docs/infrastructure-as-code) and [GitHub connection guide](https://render.com/docs/git-provider).

### Set up Google sign-in

Choose the **Audience** in **Google Auth Platform**.

- **Internal** is for people in your Google Workspace or Cloud Identity organization. Use it for internal apps and for early testing with your team when the Google Cloud project belongs to that organization.
- **External** is for apps that need to sign in people outside your organization. Use **Testing** while you test. Keep the app allowlist limited to your testers. Set the production project to **External** and publish it when you are ready.

Plan time for Google review before a public launch. Google verifies the consent screen branding before it shows your app name or logo. Google also requires approval for sensitive or restricted permissions. The starter requests only `openid email`. Those permissions do not need sensitive-scope approval. See [Google's OAuth verification rules](https://developers.google.com/identity/protocols/oauth2/production-readiness/overview).

1. Set **Branding** and **Audience** in **Google Auth Platform**.
2. Under **Clients**, create a **Web application** client with the service URL followed by `/auth/callback` as its authorized redirect URI.
3. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` on the Render service's **Environment** page. Set `[auth].auth_allowed_emails` in the app's `config/render.toml`. Commit and deploy that change.
4. Sign in at the service URL.
5. Open `/auth/session` to check that the app recognizes you.

A browser agent can prepare the forms with your permission. Take over before Google shows the client secret. The [Google sign-in walkthrough](docs/google-oauth-walkthrough.md#use-a-browser-agent) has the handoff steps and the settings for local development.

<details>
<summary>See Google Cloud Console and Render settings</summary>

![Google Auth Platform Branding form with app name and support email fields](https://codelabs.developers.google.com/static/google-workspace-mcp-antigravity-ge/img/oauth-consent-screen.png)

![Google Auth Platform Audience page with the user type and Make external button](https://codelabs.developers.google.com/static/google-workspace-mcp-antigravity-ge/img/audience-screen.png)

![Google OAuth client form with the Authorized redirect URIs field](https://codelabs.developers.google.com/static/google-workspace-mcp-antigravity/img/oauth_client.png)

The Google screenshots show example values. Enter your own app name, support email, and redirect URI. Screenshots from [Google's branding and audience guide](https://codelabs.developers.google.com/google-workspace-mcp-antigravity-ge) and [Google's OAuth client example](https://codelabs.developers.google.com/google-workspace-mcp-antigravity).

![Render service Environment page with variable values hidden and an Edit button](https://render.com/docs-assets/bfa2c8f8594e356d1f5b657c3ec3bd98238d7fc71634dea157a8679907bd6e00/env-vars-dashboard.png)

Screenshot from the [Render environment variables guide](https://render.com/docs/configure-environment-variables).

</details>

## What the scaffold includes

| Area | What the default app includes |
| --- | --- |
| API | FastAPI, typed requests and responses, a health route, and interactive OpenAPI docs at `/docs`. The sample Items API lets each signed-in user list, create, edit, and delete their own items. |
| Database | One Postgres database per app, SQLAlchemy, and Alembic migrations. Use Docker Compose for the local database. |
| Website and phone app | Expo, React Native, React Native Web, TypeScript, and NativeWind in `client/`. One codebase builds the website, the iOS app, and the Android app. The scaffold includes a landing page, sign-in, a signed-in home screen, light and dark modes, responsive layouts, static HTML for search engines, and accessibility checks. `--frontend vite` gives a web-only React and Vite app instead. |
| Sign-in | Google sign-in with an email allowlist and signed session cookies. The phone app signs in through the system browser and keeps a device credential. Each app has its own credentials. |
| Agent access | An app-specific CLI with JSON output and an MCP server that runs locally over standard input and output. Both call the API with scoped agent keys in Google mode. |
| Deploy and checks | A Dockerfile, a Render Blueprint, backend and frontend tests, lint checks, and GitHub Actions CI. |
| Project guides | `AGENTS.md` for coding agents and `PRODUCT.md` for product scope. Apps with a frontend also get `DESIGN.md` and one design-token file. |

![One API for people and agents: a person uses the website or the iOS and Android app, an AI agent uses the CLI or the MCP server, and all of them call one FastAPI API that alone reads and writes Postgres.](docs/diagrams/one-api-three-doors-expo.svg)

### Public API discovery

FastAPI apps include `/llms.txt` and `/llms-openapi.json`. Both return 404 until you set `[llms_txt].llms_txt_public_url` in the active TOML file. An app with legacy settings uses `LLMS_TXT_PUBLIC_URL`. The app then serves them only on that host. Follow the generated README to list public pages and mark public API routes. The standard schema at `/openapi.json` still includes protected routes.

### Backend logs and Umami analytics

**Backend logs are on by default.** Start the backend in a Herdr terminal with the [local setup command](#run-the-app). Call `curl -i http://localhost:8000/health` from a second terminal. Copy `X-Request-ID` from the response and find that ID in the backend terminal's JSON logs. On Render, use the service's **Logs** page. The logs include status and duration. They leave out raw URLs, credentials, and request bodies.

**Umami page views are opt-in.** The generated web app includes tracking. We recommend self-hosting Umami on Render so you control its domain, settings, and updates. The [Umami setup guide](docs/umami-setup.md) also covers connecting an existing instance or using Umami Cloud.

## Let agents use your app

Each Google-mode app with a FastAPI backend has its own CLI (`my-app`) and MCP server (`my-app-mcp`). Both call the app's API with an **agent key** tied to one person. A key has read access by default.

1. In the app folder, run `.venv/bin/my-app login --api-url https://my-app.onrender.com` after Google sign-in is set up. Add `--write` to ask for write access.
2. Open the approval page that the CLI shows. Sign in with Google. Type the code shown in your terminal. Click **Approve**.
3. The CLI saves the key in `~/.config/my-app/` by default. The MCP server reads the same config.

The API checks the key's scope. The MCP server exposes read tools by default. To add create and update tools, approve a write key. Set `MY_APP_MCP_ALLOW_WRITES=true` where the MCP server runs. Delete is available in the CLI and requires `--yes`.

`my-app keys list` shows your keys. `my-app logout` revokes the key on the server and removes it from this computer. Use `/auth/cli/keys/manage` to list and revoke keys in the browser.

For a machine that cannot use browser approval, the operator can make a key by hand. Run `.venv/bin/python -m app.auth.agent_keys new --id my-laptop --actor <user_id> --out my-laptop.agent-key` in the app folder. Add the printed entry to `AGENT_CREDENTIALS` on the server. Point the CLI at the key file. See the [Google auth design guide](docs/google-auth-setup-guide.md#env-keys-the-break-glass-path).

The "CLI and MCP Server" section of the generated README has the command to add the MCP server to Claude Code.

## Sign-in and hosting options

Choose the sign-in provider and hosting provider independently. Google sign-in and Render are the defaults.

| Choice | Default | Other option | When to use the other option |
| --- | --- | --- | --- |
| Sign-in | Google | Logto (`--auth-provider logto`) | You need one login across many apps. You must host Logto yourself. |
| Hosting | Render | Railway (`--deploy-target railway`) | You already use Railway. The CLI can create paid Railway resources without asking for confirmation. See the [hosting trade-offs](docs/choosing-options.md#hosting-render-or-railway). |

Read [choosing-options.md](docs/choosing-options.md) before you choose an option other than the default. The setup steps are in [Other options: Logto and Railway](#other-options-logto-and-railway).

## Useful options

| Option | Effect |
| --- | --- |
| `--description "..."` | One-line description. The default is `A mini-app`. |
| `--no-github` | Do not create a GitHub repo. |
| `--no-deploy` | Do not call Render. `render.yaml` is still created. |
| `--output-dir PATH` | Choose the parent folder for the generated app. The default is the folder that holds `agentic-app-bootstrap`. |
| `--frontend vite` | A web-only React and Vite frontend in `frontend/` instead of the Expo app. Logto apps use Vite by default. |
| `--no-frontend` | Backend only. No frontend and no `DESIGN.md`. |
| `--variant lightweight-api` | Generate FastAPI, Postgres, the app CLI, and MCP without a frontend. |
| `--auth-provider logto` | Use Logto for sign-in. See [choosing-options.md](docs/choosing-options.md). |
| `--deploy-target railway` | Deploy on Railway. See the risks in [choosing-options.md](docs/choosing-options.md). |
| `--dry-run` | Show the plan. Make no changes. |
| `--preflight` | Check your logins and tools. Make no changes. |
| `--resume` | Continue a partial run from `.bootstrap-state.json`. |
| `--json` | Print one JSON result for agents and scripts. Put it before `create-app`. |

Run `.venv/bin/agentic-app-bootstrap create-app --help` for every option.

### Known limits

- `--variant static-dashboard` generates neither a frontend nor the FastAPI entry point that the default Dockerfile needs. Use the default variant for a web app.
- `--no-db` removes the database package that FastAPI imports at startup. Keep Postgres enabled for backend apps.
- Omit explicit default ports in `APP_BASE_URL`, such as `:443` for HTTPS. They can break Google sign-in and CLI key approval.

### Other bootstrap commands

| Command | Effect |
| --- | --- |
| `agentic-app-bootstrap list-apps` | Read the local bootstrap registry and print JSON. |
| `agentic-app-bootstrap agent-context` | Print the bootstrap CLI's commands and options as JSON. |
| `agentic-app-bootstrap admin init-keystore` | Store the Logto admin credential in an encrypted file. |
| `agentic-app-bootstrap teardown <name>` | Delete the app's recorded Railway and Logto resources after confirmation. Manage Render resources in Render. |

## Change how an app looks

The starter runs in desktop and mobile browsers, and as an iOS and Android app.

Open the generated app folder in your coding agent. Set up the [Impeccable skill](https://impeccable.style/docs/).

1. Run `$impeccable init` in the agent. Update `PRODUCT.md` with who will use the app and what they need to do.
2. Run `$impeccable shape <screen>` to plan the first screen. Agree on the visual direction with the agent. Record that direction in the starter `DESIGN.md`.
3. Ask the agent to apply the design to the frontend. Keep shared design values such as colors, fonts, and spacing in `client/src/design/tokens.ts` (`frontend/src/design/tokens.ts` in a Vite app).
4. Open the web dev server in a browser. Check light and dark mode at desktop and phone widths. Check the phone app in the iOS simulator or Android emulator too.

<details>
<summary>See the generated frontend</summary>

| Sign-in in dark mode | Welcome in light mode |
| --- | --- |
| ![Default Google sign-in screen in dark mode](docs/screenshots/sign-in-dark.png) | ![Default signed-in welcome screen in light mode](docs/screenshots/welcome-light.png) |

[Setup screen before Google is configured](docs/screenshots/setup-light.png) · [Welcome screen at phone width in dark mode](docs/screenshots/welcome-mobile-dark.png)

These are local captures of the generated app. The welcome screens use a sample user. They show the `--frontend vite` starter; the Expo starter has a different layout.

</details>

## Add an AI provider

Choose the provider and SDK for your app. Run the SDK in FastAPI so the browser, CLI, and MCP server use the app's existing API.

1. Add the provider's variable name to the generated app's `.env.example`. Leave its value empty.
2. Set the real key in the backend process environment. For local work, use the app's gitignored `.env`. On Render, use the web service's **Environment** page.
3. Read the key from backend settings. If your local SDK reads the process environment directly, start Uvicorn with `--env-file .env`.

Keep keys out of Git, frontend code, logs, and agent chat. An agent can prepare the variable name and code. The operator adds the value to the backend environment.

## For agents

- Any coding agent that can run shell commands works: Claude Code, Codex, Grok, Muse, Antigravity, and others.
- To start a new app, follow the [local bootstrap steps](#local-bootstrap-steps-for-coding-agents). The CLI returns one JSON result.
- Every app has its own CLI and MCP server. With Google sign-in they use agent keys, never Google tokens.
- To explain a concept to a person who is new to coding, use the [beginner guide](docs/beginner-guide.md).
- See the [agent manual](docs/agent-manual.md).
- `agentic-app-bootstrap` and the apps it creates no longer load `~/.agentic-apps.env`. If you have that file, move the values you still need into `.env` in this checkout (for the CLI) or into each app's own `.env`. Then delete the old file.
- An app made before `AGENTS.md` became the guide can have edited rules in `CLAUDE.md`. After `copier update`, `CLAUDE.md` has conflict markers. Move the app's own rules into `AGENTS.md`. Then make `CLAUDE.md` the new short file: the title, `@AGENTS.md`, and one note. `AGENTS.md` keeps any lines that you added to it.

## Other options: Logto and Railway

The default bootstrap uses your existing `gh` and `render` logins. Put the production Google sign-in settings on the Render service.

[Logto](https://logto.io) is an open-source sign-in service that you host yourself. Use it when you want one account across several apps. With Railway, `create-app` registers the app using your Logto admin credentials. With Render, register the app in Logto yourself. Then configure the generated app with its own Logto credentials.

1. Deploy your own Logto instance. See the [Logto docs](https://docs.logto.io).
2. In the Logto Admin Console, create a Machine-to-Machine app with the "Logto Management API access" role. `agentic-app-bootstrap` uses it to create each app's sign-in resources.
3. Copy `.env.example` to `.env`. Fill in the Logto section.
4. Store the Machine-to-Machine secret in an encrypted file. Then delete `LOGTO_M2M_APP_SECRET` from `.env`. Keep `LOGTO_M2M_APP_ID`:

   ```bash
   .venv/bin/agentic-app-bootstrap admin init-keystore
   ```

5. Create the app. Use your own domain for the API identifiers (`https://<app>.<domain>/api`):

   ```bash
   .venv/bin/agentic-app-bootstrap create-app my-app --deploy-target railway --auth-provider logto \
     --platform-domain your-domain.example --railway-workspace "your workspace"
   ```

The Railway target also needs `railway login`. It needs no Railway token in any file, and the CLI ignores an exported `RAILWAY_TOKEN` or `RAILWAY_API_TOKEN`. If your Railway login has more than one workspace, pass `--railway-workspace`. Railway is risky: read [choosing-options.md](docs/choosing-options.md) first. See [docs/logto-setup-guide.md](docs/logto-setup-guide.md) and [docs/README.md](docs/README.md).

## Documentation

| Guide | Read it when |
| --- | --- |
| [beginner-guide.md](docs/beginner-guide.md) | You are new to Python, Postgres, FastAPI, or the command line. |
| [google-oauth-walkthrough.md](docs/google-oauth-walkthrough.md) | You set up Google sign-in: client ID, secret, and redirect URIs. |
| [architecture.md](docs/architecture.md) | You want to know how the parts fit together, and the data model. |
| [choosing-options.md](docs/choosing-options.md) | You consider Logto or Railway. |
| [docs/README.md](docs/README.md) | You need every other guide. |

## Work on `agentic-app-bootstrap` itself

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest tests/ -x -q
.venv/bin/ruff check .
```

- `agentic_app_bootstrap/`: the `agentic-app-bootstrap` command (Typer)
- `templates/mini-app/`: the Copier template for new apps
- `tests/`: template, bootstrap, and integration tests
- `docs/`: guides. Start at [docs/README.md](docs/README.md).
- `docs/diagrams/`: diagram sources (`.html`) and images (`.svg`). See [docs/diagrams/README.md](docs/diagrams/README.md).
- `PRODUCT.md`: what this project is for and what it does not do

## License

[MIT](LICENSE).
