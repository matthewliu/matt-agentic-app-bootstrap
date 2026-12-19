# Documentation index

Start with the [README](../README.md). Then read only the guides that match your task.

## Start here

| Guide | Read it when |
| --- | --- |
| [beginner-guide.md](beginner-guide.md) | You are new to Python, virtual environments, Postgres, FastAPI, or the command line. Agents use it to explain concepts. |
| [google-oauth-walkthrough.md](google-oauth-walkthrough.md) | You create the Google client ID and secret, and set the redirect URIs. |
| [umami-setup.md](umami-setup.md) | You connect analytics for a web app or host Umami on Render. |
| [architecture.md](architecture.md) | You want to know why the stack serves people and agents, how the API checks each request, and the starting data model. |
| [choosing-options.md](choosing-options.md) | You consider Logto instead of Google, or Railway instead of Render. |

## Reference

| Guide | Read it when |
| --- | --- |
| [google-auth-setup-guide.md](google-auth-setup-guide.md) | You need the design of Google sign-in and agent keys. |
| [agent-manual.md](agent-manual.md) | An agent runs `agentic-app-bootstrap` or calls an app's CLI or MCP server. |
| [bootstrap-process-flow.md](bootstrap-process-flow.md) | You need each step that `create-app` runs, and how to resume a failed run. |
| [SECURITY.md](SECURITY.md) | You change auth, credentials, or the bootstrap pipeline. |
| [agent-auth-contract.md](agent-auth-contract.md) | You change how the generated CLI or MCP server authenticates, including `<app> login`. |
| [diagrams/README.md](diagrams/README.md) | You add or change a diagram. |

Each new app also has its own `README.md` (setup, Google sign-in, deploy, CLI and MCP server), `AGENTS.md` (the rules every coding agent follows; `CLAUDE.md` imports it), and `PRODUCT.md` (what the app is for and what it does not do). An app with a web frontend also has `DESIGN.md` (design tokens, themes, breakpoints).

## Other options: Logto and Railway

Logto and Railway are supported options, not the defaults. Read [choosing-options.md](choosing-options.md) first. Railway has known risks. The README section "Other options: Logto and Railway" gives the setup steps.

| Guide | Contents |
| --- | --- |
| [logto-setup-guide.md](logto-setup-guide.md) | How to run your own Logto and connect an app to it. |
| [solutions/integration-issues/railway-deploy-prefix-not-found-link-app-dir.md](solutions/integration-issues/railway-deploy-prefix-not-found-link-app-dir.md) | A solved Railway deploy failure. |
| [lessons-mobile-deployment.md](lessons-mobile-deployment.md) | Historical notes from the retired Expo template (March 2026). |

## History

Plans, reviews, and research from past changes are not in the current files.
