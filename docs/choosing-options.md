# App options

Every app uses Google sign-in and deploys to Render. The only choice is the frontend: Expo, or none. This guide also tells owners of apps made with a removed option what still works.

## Sign-in: Google

- Each app has its own Google OAuth client and its own email allowlist (`AUTH_ALLOWED_EMAILS`).
- You run no sign-in server. Google does the account work.
- Agents use agent keys that you issue for one person.
- Setup: the [Google sign-in walkthrough](google-oauth-walkthrough.md).
- Each app has its own sign-in, so a person signs in to each app once.

### Logto (removed)

Logto sign-in was removed in December 2026. The static-dashboard variant, the admin keystore, and the `admin` and `teardown` commands were removed with it. The git tag `logto-final` is the last version that has them.

- **`create-app` refuses Logto.** `--auth-provider logto` stops with the error `LOGTO_REMOVED`. To keep using Logto, run `agentic-app-bootstrap` from the git tag `logto-final`.
- **`--resume` refuses a Logto run.** It stops with `LOGTO_REMOVED` before it changes anything. An old Railway run with no `auth_provider` in its state file counts as a Logto run. A static-dashboard run stops the same way, with `VARIANT_REMOVED`. Finish the run from the tag `logto-final`. Or stop the run:
  1. Delete the hosted resources that the run created. [Delete an app](#delete-an-app) gives the steps.
  2. For a Logto run, delete its applications in the Logto console.
  3. Delete the app folder and its `.bootstrap-state.json`. Do this last, because the state file holds the resource IDs.
  4. Start a new run.
- **An existing Logto app keeps working.** Its own code does not change.
- **Copier stops on a Logto app** with a message. `copier update`, `copier recopy`, and `copier copy --data-file` do not change the app. An app made before the `auth_provider` question has no recorded answer, so Copier treats it as a Logto app and also stops. A static-dashboard app stops the same way. `copier update --vcs-ref logto-final` does not work on an app made by `create-app`, because its answers file records no template commit (`_commit`). To re-render a Logto app from the last Logto template, do these steps:
  1. Commit all changes in the app. The re-render overwrites files, and git shows what it changed.
  2. Check out the tag in a separate folder: `git worktree add --detach <checkout> logto-final` in this repo.
  3. Run `copier copy <checkout>/templates/mini-app <folder that holds the app> --data-file <app>/.copier-answers.yml --overwrite --trust --skip-tasks`.
  4. Read `git diff` in the app. Keep the template changes you want and restore your own code.

## Hosting: Render

- `render.yaml` (a Blueprint) declares one web service and one Postgres database.
- `create-app` checks `render.yaml` but creates nothing on Render. You apply the Blueprint, see the monthly cost, and confirm.
- Secrets live only in the web service's environment, set by you in the dashboard. `render.yaml` holds no secret values.
- The database accepts no connections from outside Render.

### Railway (removed)

Railway hosting was removed on 2026-12-22. Render is the only deploy target. The git tag `railway-final` is the last version with Railway.

- **`create-app` refuses Railway.** `--deploy-target railway` stops with the error `RAILWAY_REMOVED`. `--no-railway` and `--railway-workspace` stop with `REMOVED_FLAG`. Old scripts fail with a message; they do not make a different app. For a Render app, remove these flags. Use `--no-deploy` to skip the Render calls.
- **`--resume` refuses a Railway run.** It stops with `RAILWAY_REMOVED` before it changes anything. A state file with no `deploy_target` field is from a Railway run. To stop the run, delete the Railway project as [Delete a Railway app](#delete-a-railway-app) describes, then delete the app folder and start a new run.
- **An existing Railway app keeps running on Railway.** Its own code does not change. Bootstrap no longer creates, updates, or resumes it.
- **Copier stops on a Railway app** with a message. `copier update`, `copier recopy`, and `copier copy --data-file` do not change the app. An app made before the `deploy_target` question has no recorded answer, so Copier treats it as a Railway app and also stops.
- **Do not force the answer.** `copier update --data deploy_target=render` on an old Railway app passes the validator. It leaves a half-moved app: Render files beside Railway settings and code. This is not supported, as for Logto and Vite apps.
- **To move an app to Render,** create a new app with `create-app` and copy your own code into it. Then delete the Railway project.

## Delete an app

Bootstrap has no command to delete an app. Delete the hosted resources yourself.

- **Render:** delete the web service and the Postgres database in the Render dashboard. If you did not apply the Blueprint, Render has no resources for the app.
- **Railway (old apps):** follow "Delete a Railway app" below.

### Delete a Railway app

A Railway workspace can hold other projects with similar names. Find the exact project before you delete anything.

1. Find the Railway project of the app.
   - If the app folder has a `.bootstrap-state.json` file, read it. `resource_ids.railway_project_id` is the project ID. `app_slug` is the project name. `railway_workspace` is the workspace, if the run had one.
   - A successful run deletes `.bootstrap-state.json`. If the file is missing, run `railway status` in the app folder. It shows the project that the folder is linked to.
   - Run `railway list`, or open the Railway dashboard. Confirm that a project with the same ID and name exists in the same workspace.
2. Open that project in the Railway dashboard. Delete it from the project settings. This deletes the service, the Postgres database, and the domain of the project.
3. Optional: delete the GitHub repo yourself with `gh repo delete <owner>/<name>`. This is permanent. It deletes the code and its history on GitHub.
4. Delete the old `.bootstrap-state.json` file, or delete the whole app folder. A later `create-app --resume` refuses the file with `RAILWAY_REMOVED`.

## Frontend: Expo or none

### Expo (default)

- One `client/` app builds the website, the iOS app, and the Android app from one React Native and React Native Web codebase.
- The website is a static export. FastAPI serves it, so Render still runs one web service.
- The phone app signs in through the system browser and Google. It keeps a device credential that works only on the API routes you list for it.
- Expo needs a database. `create-app` refuses a frontend with `--no-db`. Add `--no-frontend` for that app.
- Store builds, signing, and store review are not included. A phone app for the public also needs a verified HTTPS app link, which needs changes in the client and the backend.

### No frontend

Pass `--no-frontend` for the API, the CLI, and the MCP server only. The app has no `client/` and no `DESIGN.md`.

### Vite (removed)

The web-only Vite frontend in `frontend/` was removed. `create-app` refuses `--frontend vite`, and `--resume` refuses a run that started with Vite.

- **An existing Vite app keeps working.** Its own code does not change.
- **Copier stops on a Vite app** with a message. `copier update`, `copier recopy`, and `copier copy --data-file` do not change the app. Copier 9.8.0 or later is necessary; the template refuses older versions. `copier update` runs only on an app whose answers file records the template commit (`_commit`); apps made by `create-app` do not record it. To move to Expo, create a new app and copy your backend code into it.
- **Recipe web screens.** The `chat-ui`, `customer-auth`, `lifecycle-email`, and `stripe-checkout` recipes had web screens for Vite only. They have no web screens in an Expo app until they move to the Expo client.
