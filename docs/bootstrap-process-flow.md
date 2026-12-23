# Bootstrap Process Flow

This is the operator reference for the Python `agentic-app-bootstrap create-app` pipeline. Every app deploys to Render. Railway was removed on 2026-12-22. See [Railway (removed)](choosing-options.md#railway-removed).

## Render pipeline

A run has seven steps:

1. Preflight: `uv --version` reports uv 0.13.0 or newer. The `render` CLI is on `PATH`, `render whoami` succeeds, and `render workspace current` returns the active workspace. For an app with the Expo frontend, `pnpm --version` reports pnpm 10.
2. Template: Copier renders the app with `render.yaml` and Google sign-in (`auth_provider=google`).
3. Python lock (every app): `uv lock` writes `uv.lock`. It installs no packages. The first commit holds the lockfile, so the first Render build and CI use `uv sync --locked`. A failure stops the run before any GitHub change, with `UV_LOCKFILE_FAILED` and `retryable: true`. The checkpoint name is `uv_lock`.
4. Lockfile (Expo frontend only): `pnpm install --lockfile-only` writes `pnpm-lock.yaml`. It installs no packages. The first commit holds the lockfile, so the first Render build and CI use `pnpm install --frozen-lockfile`. A failure stops the run before any GitHub change, with `PNPM_LOCKFILE_FAILED` and `retryable: true`.
5. Validate: `render blueprints validate render.yaml -w <workspace-id> -o json` runs live. An invalid Blueprint stops the run before any GitHub change.
6. GitHub (optional): the repo is created and `main` is pushed.
7. Result: `render.status` is `awaiting_blueprint_apply`, `auth.status` is `not_configured`, and `render.blueprint_url` is the `https://render.com/deploy?repo=...` link when the run created the repo.

The operator applies the Blueprint from that link or from New > Blueprint in the Render dashboard. That click creates the billable resources. If no deploy starts, start one manual deploy. See the [README](../README.md#create-an-app-with-github-and-render) for cost. To turn on sign-in, follow the generated app's README, section "Google sign-in", and [google-auth-setup-guide.md](google-auth-setup-guide.md).

`--no-deploy` skips the Render calls. Copier still writes `render.yaml`.

For command examples, see the [README](../README.md#useful-options). Run `agentic-app-bootstrap create-app --help` for every flag.

## Running a Bootstrap

Run the CLI from `agentic-app-bootstrap`. The CLI runs each folder-scoped command in the new app folder.

```bash
uv run agentic-app-bootstrap create-app my-sample-app \
  --description "Sample app"
```

The target is a sibling directory:

```text
<folder that holds agentic-app-bootstrap>/my-sample-app/
```

`--no-frontend` skips the web frontend for the `full` variant. The CLI puts the description on one line before it writes GitHub metadata or generated TOML.

## Progress Output

Human-mode commands print a completion line after each checkpoint, for example `✓ Application template rendered` and `✓ Render Blueprint validated (no Render resources created)`. Before a step that can take some time, such as the Blueprint check or the Git push, the CLI prints a `→` line. The run ends with a summary line:

```text
Scaffolded my-sample-app (variant=full, dry_run=False)
```

Flags and resume checkpoints can omit lines for work that is intentionally skipped.

`agentic-app-bootstrap --json create-app ...` suppresses these human lines and writes exactly one machine-readable JSON envelope to stdout.

### Proving the output contract

The CLI-level regression test invokes the Typer command, makes the orchestrator emit representative progress events, and asserts that they appear before the final `Scaffolded ...` summary:

```bash
uv run pytest \
  tests/unit/test_agentic_app_bootstrap_cli.py::TestCreateAppFlags::test_human_mode_prints_orchestrator_progress \
  tests/unit/test_agentic_app_bootstrap_cli.py::TestCreateAppFlags::test_json_mode_suppresses_human_progress_callback \
  -q
```

## Inputs and preflight

- The CLI validates the lowercase, hyphenated app slug and the variant and flag combination.
- A removed flag stops the run with `REMOVED_FLAG`. `--no-railway` and `--railway-workspace` are removed flags.
- `--deploy-target railway` stops the run with `RAILWAY_REMOVED`. `--deploy-target render` is accepted and changes nothing.
- `--auth-provider logto` stops the run with `LOGTO_REMOVED`. `--variant static-dashboard` stops it with `VARIANT_REMOVED`.
- The CLI loads no settings file. It does not load `./.env`. It uses only the `gh` and `render` logins of the person who runs it.

Use `--preflight` to run only the login and tool checks, or `--dry-run` to preview the resolved configuration without external calls.

## Resumable state

The target app owns `.bootstrap-state.json`. It contains checkpoint booleans and non-secret resource identifiers. It never stores provider secrets.

- A fresh run creates new state.
- `--resume` reads the state and skips completed checkpoints.
- Retryable failures preserve state for a later resume.
- Structural failures are marked non-retryable so resume cannot loop over a configuration that needs a code or operator fix.
- Full success deletes the state file.
- `--resume` refuses some old runs before `--dry-run`, `--preflight`, or any write. It exits 1, the error is not retryable, and the state file does not change:
  - A Logto run stops with `LOGTO_REMOVED`. A run counts as Logto when the state file records `auth_provider: logto`, or when it is an old Railway state file with no `auth_provider` field. Finish that run from the git tag `logto-final`.
  - A static-dashboard run stops with `VARIANT_REMOVED`.
  - A Railway run stops with `RAILWAY_REMOVED`. A state file with no `deploy_target` field counts as a Railway run. Delete the Railway resources that the run made, as [Delete a Railway app](choosing-options.md#delete-a-railway-app) describes.
  - To start again after a refusal, delete what the run created first, then the app folder and its `.bootstrap-state.json`.

## Commit and push over HTTPS

The generated app is initialized as a Git repository, committed, and pushed to the HTTPS URL returned by GitHub. The Git wrapper:

- disables interactive credential prompts;
- updates an existing `origin` on resume;
- checks every Git command's exit status;
- preserves a retryable state checkpoint when commit or push fails.

A failed or timed-out push is never recorded as a successful checkpoint.

## Failure and Recovery

The failure message identifies the checkpoint, a stable error code, whether the failure is retryable, and the state path. For a retryable failure:

```bash
uv run agentic-app-bootstrap create-app my-sample-app \
  --resume
```

Use the same variant and feature flags as the original command. Completed provider steps are skipped; only unfinished work is retried.

To see the exact arguments, folder, exit code, stdout, and stderr of each `render` command:

```bash
AGENTIC_CORE_DEBUG=1 uv run agentic-app-bootstrap create-app <app-name> ...
```

Mocks prove the wrapper follows the expected contract. A live smoke run proves that the current external CLI still honors it.

## Safety Invariants

- `create-app` creates no paid resource. The person applies the Blueprint.
- Provider adoption must match the requested app identity.
- External CLI success requires a checked zero exit code and, where available, parseable structured output.
- GitHub uses HTTPS and cannot prompt interactively during bootstrap.
- Human mode remains visibly active; JSON mode remains machine-parseable.
- Secrets never enter `.bootstrap-state.json`.
