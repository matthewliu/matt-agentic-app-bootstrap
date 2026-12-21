# Deployment Patterns

## Multi-Stage Dockerfile (Python + Node)
```
FROM node:26-slim AS frontend-build   # Build stage: pnpm install + expo export (client/dist)
FROM python:3.15-slim                  # Runtime: pip install + COPY --from=frontend-build
```
Keeps Node (~200MB) out of production image. Google sign-in needs no build-time values: the browser asks the backend.
Source: a past review record, feedback_fullstack_deploy

## Railway Region Configuration
Railway defaults to `asia-southeast1` if not explicitly set. Bootstrap script sets region via `serviceInstanceUpdate` GraphQL mutation after service creation. Default: `us-west1`. Override via `RAILWAY_REGION` env var.
Source: bootstrap-fixes session (2026-03-17)

## Railway Domain Parsing
`railway domain` CLI output can include decorative text (e.g., `ServiceDomaincreated:🚀https://...`). Extract hostname with `grep -oE '[a-z0-9-]+\.up\.railway\.app'` — never use naive prefix stripping.
Source: bootstrap-fixes session (2026-03-17)

## Railway Deploy Trigger
Every `railway variable set` call triggers a new deployment. The bootstrap intentionally triggers two deploys: first with env vars, second with CORS_ORIGINS (needs the domain from the first deploy). Docker image is cached so the second deploy is fast (~60s).
Source: a past review record

## Railway Deploy Is Directory-Scoped (link before `up`)
`railway up` resolves the target project/environment from the CURRENT DIRECTORY's link, not from flags. `railway init` links the dir it ran in (the orchestrator cwd), NOT the later-rendered app dir — so `railway up` from the app dir fails `prefix not found` / `No linked project found`, and `-p`/`-e` flags do NOT fix it (`--project` even requires `--environment` and still fails). Fix: `railway link -p <id> -s <service> -e production` IN the app dir, then bare `railway up -d`. Pass all three link flags so it stays non-interactive.
Source: my-sample-notes-app live bootstrap (2026-07-15); full writeup in docs/solutions/integration-issues/railway-deploy-prefix-not-found-link-app-dir.md

## Railway Does Not Auto-Inject DATABASE_URL
Adding a Postgres service does NOT expose `DATABASE_URL` to the app service. Set it explicitly as a reference var on the app service: `DATABASE_URL=${{Postgres.DATABASE_URL}}`. Without it the app crash-loops on boot (Starting/Stopping).
Source: my-sample-notes-app live bootstrap (2026-07-15)

## pnpm 10 Blocks Dependency Build Scripts
pnpm 10 refuses to run dependency build scripts (e.g. esbuild) by default → frontend build fails with `ERR_PNPM_IGNORED_BUILDS`. Do NOT downgrade pnpm. Approve the specific trusted scripts via `"pnpm": { "onlyBuiltDependencies": ["esbuild"] }` in the workspace package.json, and keep `npm i -g pnpm@10`.
Source: my-sample-notes-app live bootstrap (2026-07-15)

## Type Errors Do Not Block the Docker Build
`expo export` does not run `tsc`, so the Docker build passes with type errors. The generated CI runs `npx tsc --noEmit` in `client/`, and Render deploys only after CI passes (`autoDeployTrigger: checksPass`). Run `pnpm typecheck:client` before you push. The generated AGENTS.md says this too.

Earlier Vite apps ran `tsc && vite build` in the Docker build, so an unused import or an unused destructured parameter failed the deploy. The Vite frontend was removed.

Source: bootstrap-fixes session (2026-03-17), an early deploy failure (2026-03-18), Expo default (2026-12-19)
