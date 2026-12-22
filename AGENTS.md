# Agentic App Bootstrap (`agentic-app-bootstrap`)

`agentic-app-bootstrap` is a Python CLI and a Copier template. One command creates a new FastAPI app with Google sign-in, an Expo frontend for the web, iOS, and Android, a CLI, an MCP server, tests, CI, and a Render Blueprint. This repo is not a deployable app. Read `README.md` for the user view and `PRODUCT.md` for scope.

This file is the project guide for every coding agent. `CLAUDE.md` imports it (`@AGENTS.md`), so add rules here, not there.

**Core principle:** every generated app serves people and agents with one set of rules. The web app, the CLI, and the MCP server all call the same typed API, and only the API opens the database. Keep this true in every template change. `docs/architecture.md` explains it.

## Communication and documentation

- Use plain English in replies. Lead with the answer. Keep replies short.
- Write technical docs in ASD-STE100-style Simplified Technical English: one idea per sentence, one action per instruction, one meaning per term.
- Keep exact code, commands, API names, and quoted text.
- Many readers are new to coding. Explain a technical term the first time you use it.

## Commands (verified)

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"     # needs 3.12+; else python3.12 or `uv venv --python 3.12 --seed .venv`
.venv/bin/python -m pytest tests/ -x -q                          # full suite (integration tests need network for pip)
.venv/bin/python -m pytest tests/unit -q                         # faster, no app installs
.venv/bin/ruff check .                                           # lint

.venv/bin/agentic-app-bootstrap create-app <name> --no-github --no-deploy # local app only
.venv/bin/agentic-app-bootstrap create-app <name> --description "..."     # GitHub repo + validated render.yaml
.venv/bin/agentic-app-bootstrap create-app <name> --dry-run               # plan only, no changes
.venv/bin/agentic-app-bootstrap create-app <name> --preflight             # check logins and tools only
.venv/bin/agentic-app-bootstrap --json create-app <name> --scaffolded-by agent
```

## Defaults

| Choice | Default | Other option |
| --- | --- | --- |
| Hosting | Render: one `render.yaml` Blueprint per app. The person applies it; the CLI creates no paid resource. | `--deploy-target railway` (risky; creates paid resources itself) |
| Sign-in | Google OpenID Connect, server-side, signed HttpOnly session cookie, `AUTH_ALLOWED_EMAILS` allowlist | — |
| Agent auth | Per-app agent keys (`agk.<id>.<secret>`). A person runs `<app> login` and approves in the browser; the key hash goes in the app's `agent_keys` table. `AGENT_CREDENTIALS` holds break-glass and headless keys. | — |
| Data | One Postgres per app | — |
| Frontend | Expo universal app in `client/` (web, iOS, Android from one React Native + React Native Web codebase). Needs a database. | `--no-frontend` (required with `--no-db`). The Vite frontend was removed. |
| Design | One token file per app: `client/src/design/tokens.ts`, explained in the app's `DESIGN.md` | — |

Render became the default on 2026-11-05 after Railway's October 2026 environment-variable incident. Google sign-in became the default on 2026-11-10 (PR #10). Logto sign-in, the static-dashboard variant, the admin keystore, `admin`, and `teardown` were removed in December 2026. The git tag `logto-final` keeps the last version that has them.

## Security boundaries (call out any change to these, or to data access, in the PR)

- A Google app shares nothing with other apps: own OAuth client, session secret, allowlist, and agent keys.
- Never accept a Google token as a machine credential. Agents use agent keys only.
- The CLI login (`/auth/cli/*`) follows the RFC 8628 device flow. Keep these: the person types the code (the page ignores `?user_code=`), each code works once and expires in 10 minutes, a key acts only for the person who approved it, and every request rechecks the allowlist. Never store or log a key or a `device_code` in plain text. See `docs/agent-auth-contract.md` and `docs/SECURITY.md`.
- Protected routes return 503 `auth_not_configured` until the operator sets the Google settings. Do not weaken this.
- Expo native sign-in (`/auth/mobile/*`) uses PKCE, a single-use 2-minute code, and a hashed `mbl1.` credential. The credential works only on routes listed by handler in `NATIVE_APP_OPERATIONS` (`app/auth/mobile.py`). Do not add CLI-login, agent-key, or admin routes to that list.
- Never put a literal secret `value` in `render.yaml`. Keep `ipAllowList: []` on databases. The generated `tests/unit/test_render_blueprint.py` checks both.

## Rules a new agent would not guess

- **The deploy target comes from command-line flags only.** No env var or `.env` value selects Railway. `--no-railway` or `--railway-workspace` on the command line still select Railway, so existing agent scripts keep working.
- **The Copier default for `auth_provider` stays `logto`, and its validator refuses `logto`.** The `variant` choice `static-dashboard` also stays. The `auth_provider` validator refuses it first. Reason: on update, when a recorded answer fails its validator, Copier uses the question default instead. The `variant` default `full` passes, so the app would silently become `full`. A refusal works only when the question's default also fails. Apps made before the `auth_provider` question have no recorded answer, so they get `logto`. `copier update`, `recopy`, and `copy --data-file` on an old Logto app must stop with a message that names the tag `logto-final`, not change the app. The CLI always passes `google`. `tests/integration/test_copier_update.py::test_copier_never_changes_an_old_logto_app` checks the refusal. Some template files still have `{% if auth_provider == 'google' %}` gates that are always true.
- **`AGENTS.md` is the agent guide, here and in generated apps. `CLAUDE.md` only imports it.** Codex and Muse read `AGENTS.md` first, and Muse ignores `CLAUDE.md` when both exist, so a rule kept only in `CLAUDE.md` reaches Claude alone. Generated `AGENTS.md` for a Render app must stay under 100 lines. `tests/unit/test_claude_scaffolding.py` checks that shape for both config styles, with and without a frontend. Railway apps with a frontend are over the limit.
- **Design values live only in the app's token file** (`client/src/design/tokens.ts`). `tailwind.config.ts` reads it. Tests reject hex colors outside the token files.
- **The Copier default for `frontend_framework` stays `vite`, and its validator refuses `vite`.** Apps made before the question have no recorded answer, so they get `vite`. `copier update`, `recopy`, and `copy --data-file` on an old Vite app must stop with the message, not change the app. The CLI always passes `expo`. Keep `_min_copier_version` and the `copier` floor in `pyproject.toml` at 9.8.0 or later: older Copier skips validation of a default answer. `tests/unit/test_frontend_template.py` and `tests/integration/test_copier_update.py::test_copier_never_changes_an_old_vite_app` check the refusal.
- **Diagrams use the `diagram-design` skill, never Mermaid.** Each diagram is a `.html` source plus an exported `.svg` in `docs/diagrams/`. The style is `docs/diagrams/diagram-style.md` (marker: `.diagram-design`). Some diagrams also ship in the template; `tests/unit/test_template_diagrams.py` fails when the copies differ.
- **Before you merge a PR, run CI on it against the current main.** If another PR merged after its last CI run, update the branch and wait for CI to pass. Reason: two PRs that pass alone can fail together.
- **Mocks do not prove a CLI integration.** Run one live smoke test for a change to `gh`, `render`, or `railway` calls. See `.claude/memory/testing.md`.
- **Railway runs on `railway login` only.** The CLI never loads a `RAILWAY_*` line from `./.env`, and it removes `RAILWAY_TOKEN` and `RAILWAY_API_TOKEN` from every `railway` call (`railway.railway_env`). The workspace comes only from `--railway-workspace`, or from the state file on `--resume`. Do not add a Railway token setting.
- **No owner-specific defaults.** Other people run this CLI. The GitHub owner comes from `GITHUB_USER` or the logged-in `gh` CLI. The Railway workspace comes only from `--railway-workspace` (or the state file on `--resume`). None has a built-in value.
- **The CLI does not load `./.env`.** It uses only the GitHub, Render, and Railway logins of the person who runs it. Do not add a setting that reads a secret from a file in the working folder.

## Key directories

| Path | Contents |
| --- | --- |
| `agentic_app_bootstrap/cli.py` | Typer entry point: `create-app`, `list-apps`, `agent-context` |
| `agentic_app_bootstrap/bootstrap/` | Orchestrator, preflight, GitHub, Render, Railway |
| `templates/mini-app/` | Copier template (`copier.yml`) for every new app |
| `tests/unit/`, `tests/integration/`, `tests/contract/` | Template, CLI, and generated-app tests |
| `docs/` | Guides. `docs/README.md` sorts them into default, other options, and history. `docs/beginner-guide.md` explains concepts for new coders; use it when you explain something to a person. `docs/google-oauth-walkthrough.md` sets up Google sign-in step by step. |
| `docs/diagrams/` | Diagram sources (`.html`) and images (`.svg`) |

## Knowledge stores

- `.claude/memory/MEMORY.md`: topic index of cross-cutting learnings. Read it before you work in a listed area.
- `docs/solutions/`: solved-bug writeups with exact error strings.
- Do not write session diaries or shipped-PR summaries in either store. Git history and PR descriptions hold those.
- Plans, reviews, and research from past changes (`docs/work/` on other branches) are not current rules. Do not restore them as instructions.

## Sibling apps

Apps are created as sibling folders of this repo, each with its own GitHub repo. To check whether a template bug is systemic, look in every sibling app folder (`ls ..`).
