# Product: Agentic App Bootstrap

## Purpose

Agentic App Bootstrap (`agentic-app-bootstrap`) turns one command into a working, tested app. A person uses it in a browser or as an iOS or Android app. AI agents use the same app through its CLI and MCP server.

This is the main reason the project exists. Each app has one typed FastAPI API. The website, the phone app, the CLI, and the MCP server all call it, and none of them opens the database. So people and agents get the same sign-in, data, and input rules from the first commit.

## Users

- The maintainer, who starts new apps often.
- Friends who are new to coding. They build with coding agents and follow a setup runbook.
- Coding agents that run the command for a person and read its JSON result.

## What a new app must have

- A typed FastAPI API that a person, a CLI, and an MCP server all use with the same rules.
- Google sign-in for people. Agent keys for agents. No data before sign-in is set up.
- One Postgres database per app.
- One design-token source with light mode, dark mode, and phone, tablet, and desktop breakpoints.
- Tests and CI that pass on the first run.
- A Render Blueprint (`render.yaml`) that the person applies. The command never creates paid resources.

## Defaults

| Choice | Default | Other option |
| --- | --- | --- |
| Hosting | Render | Railway (`--deploy-target railway`). Risky: see `docs/choosing-options.md`. |
| Sign-in | Google | None. Logto sign-in was removed. The git tag `logto-final` keeps it. |
| Backend | Python 3.12 and FastAPI | None |
| Frontend | Expo: one `client/` app for the web, iOS, and Android (React Native, React Native Web, TypeScript, NativeWind). Needs a database. | Backend only (`--no-frontend`). A `--no-db` app needs it. |

## Not in scope

- Creating Google OAuth clients. Each app owner creates their own in Google Cloud Console.
- Applying the Render Blueprint or paying for resources.
- Deleting an app. Bootstrap has no teardown command. The person deletes the hosted resources in the Render or Railway dashboard. See "Delete a Railway app" in `docs/choosing-options.md`.
- A visual brand. The tokens are a neutral start. Use `/impeccable` for a real direction.
- App store builds, signing, and store review. An Expo app runs as a website and as iOS and Android development builds. Its owner adds store builds.
- A web-only Vite frontend. It was removed. An app made with it keeps working, but `copier update` stops on it. There is no move from Vite to Expo for an existing app.
- Recipe web screens that were built only for Vite. The `chat-ui`, `customer-auth`, `lifecycle-email`, and `stripe-checkout` recipes have no web screens in an Expo app until they move to the Expo client.

## Success

A new user runs the documented commands on a clean computer. The new app's tests pass, the app starts with a local Postgres, and it shows "sign-in is not configured" until Google sign-in is set up. A new user can create the Google client from `docs/google-oauth-walkthrough.md` with no other help.
