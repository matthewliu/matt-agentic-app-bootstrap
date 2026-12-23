# Deployment Patterns

## Multi-Stage Dockerfile (Python + Node)
```
FROM node:26-slim AS frontend-build      # Build stage: pnpm install + expo export (client/dist)
FROM python:3.15-slim AS python-build    # Build stage: uv sync --locked into .venv (uv 0.14.0 copied from ghcr.io/astral-sh/uv)
FROM python:3.15-slim                    # Runtime: COPY .venv and app from python-build, client/dist from frontend-build
```
Keeps Node (~200MB) and uv out of production image. `uv sync --locked` fails the build when `uv.lock` does not match `pyproject.toml`. Google sign-in needs no build-time values: the browser asks the backend.
Source: a past review record, feedback_fullstack_deploy

## pnpm 10 Blocks Dependency Build Scripts
pnpm 10 refuses to run dependency build scripts (e.g. esbuild) by default → frontend build fails with `ERR_PNPM_IGNORED_BUILDS`. Do NOT downgrade pnpm. Approve the specific trusted scripts via `"pnpm": { "onlyBuiltDependencies": ["esbuild"] }` in the workspace package.json, and keep `npm i -g pnpm@10`.
Source: my-sample-notes-app live bootstrap (2026-07-15)

## Type Errors Do Not Block the Docker Build
`expo export` does not run `tsc`, so the Docker build passes with type errors. The generated CI runs `npx tsc --noEmit` in `client/`, and Render deploys only after CI passes (`autoDeployTrigger: checksPass`). Run `pnpm typecheck:client` before you push. The generated AGENTS.md says this too.

Earlier Vite apps ran `tsc && vite build` in the Docker build, so an unused import or an unused destructured parameter failed the deploy. The Vite frontend was removed.

Source: bootstrap-fixes session (2026-03-17), an early deploy failure (2026-03-18), Expo default (2026-12-19)
