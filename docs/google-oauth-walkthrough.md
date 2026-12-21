# Google sign-in walkthrough: create the client ID and secret

New Google apps use `config/app.toml` locally. A deployed app reads only `config/render.toml` or `config/railway.toml`. If your app has no `config/app.toml`, use the legacy environment names in this guide.

### Migrate a legacy Google app

1. Make a branch and record the old non-secret settings for rollback. Leave the running service configured.
2. If you update from a versioned Copier template, pass `--data file_config=true` through your current update workflow. Run the update from the template's destination parent with `--answers-file <app>/.copier-answers.yml`. Check that the answers file records the new template revision and `file_config: true`. If you have an app repository that does not support that update layout, generate a fresh app with the same options in a scratch directory. Review and port the configuration changes into your branch.
3. Move the existing policy to TOML. Use the deployed TOML file for service settings. Use `config/app.toml` for local settings. Keep credentials in their existing secret settings.

   | Environment variable | TOML setting |
   |---|---|
   | `AUTH_ALLOWED_EMAILS` | `[auth].auth_allowed_emails` |
   | `APP_BASE_URL` | `[auth].app_base_url` |
   | `SESSION_MAX_AGE_SECONDS` | `[auth].session_max_age_seconds` |
   | `CLI_KEY_TTL_DAYS` | `[auth].cli_key_ttl_days` |
   | `CLIENT_IP_HEADER` | `[auth].client_ip_header` |
   | `CORS_ORIGINS` | `[app].cors_origins` |
   | `UMAMI_WEBSITE_ID` | `[app].umami_website_id` |
   | `UMAMI_SEND_URL` | `[app].umami_send_url` |
   | `LLMS_TXT_PUBLIC_URL` | `[llms_txt].llms_txt_public_url` |

   Set `client_ip_header` only if your proxy sets the header and strips values from callers.
4. Deploy the branch changes through the app's normal review and deployment workflow. Verify that an approved account can sign in and an unapproved account is refused. Keep the old policy variables until the rollback window ends.
5. For a rollback after cleanup, restore the old policy variables before deploying the older build. A legacy Google Railway app needs its former `APP_BASE_URL` even when Railway supplies a public domain.

This guide gives each step to make Google sign-in work for one app. It covers the Google Cloud Console, the redirect URIs, and where to put the client ID and the secret. Do it once for each app.

For the design of the sign-in code, see [google-auth-setup-guide.md](google-auth-setup-guide.md). For the words in this guide, see the [glossary](beginner-guide.md#glossary).

## What you make

You register your app with Google. Google gives you two values:

- The **client ID**. It names your app at Google. It is not secret.
- The **client secret**. Only your app's backend knows it. Never put it in Git, in the frontend, or in a chat.

You also tell Google one or more **redirect URIs**. A redirect URI is the address of your app that Google sends the browser back to after sign-in. For every app from `agentic-app-bootstrap` it ends in `/auth/callback`.

![How Google sign-in works: the browser asks the app backend to sign in, the backend sends the browser to Google, Google sends it back with a code, the backend trades the code for an ID token, checks the token and the email allowlist, and sets a session cookie.](diagrams/google-sign-in-sequence.svg)

The browser never holds a Google token. The backend checks the ID token, keeps only the user ID and the email in a signed session cookie, and drops the Google tokens.

## The order of the steps

![Set up a Google OAuth client: apply the Render Blueprint and copy the service URL, then in Google Cloud Console create a project, set branding and audience, create a Web application client with the redirect URI, copy the ID and secret, and paste them into Render; a second client is for local work.](diagrams/google-console-setup.svg)

Google needs the exact address of your app. Render gives the address only after you apply the Blueprint. So the order is:

1. Apply the Render Blueprint. Leave the Google settings empty. The app starts and shows "Sign-in is not configured".
2. Copy the service URL from the Render dashboard, for example `https://my-app.onrender.com`.
3. Do the Google steps below with that URL.
4. Put the values into Render.

For local development, skip steps 1 and 2. Use `http://localhost:8081` with the Expo dev server, `http://localhost:5173` with a Vite frontend, or `http://localhost:8000` with the backend alone. The phone app uses the same Google client and callback as the website: it needs no extra redirect URI in Google.

## Before you start

- A Google account. A personal Gmail account works.
- The app's address, for example `https://my-app.onrender.com`, or `http://localhost:8000` on your computer.
- The list of email addresses that may sign in.

## Use a browser agent

Give the agent the app name, service URL, support email, and intended audience. Use a browser signed in to the correct Google Cloud account. The agent can open the project and help you set up Branding and Audience. It can also fill in the Web application client form.

1. Check the selected Google Cloud project and the redirect URI.
2. Take over browser control before you click **Create**.
3. Copy the client ID.
4. Copy the secret or download the client JSON while Google shows it. Keep the file outside the project folder. See [Google's web server OAuth guide](https://developers.google.com/identity/protocols/oauth2/web-server).
5. Enter the secret yourself in the [app's runtime settings](#step-6-put-the-values-in-the-app).
6. Close any tabs that show the secret before you return browser control. The agent can then help check the service and sign-in flow.

For a backend you run from Herdr, use the app's gitignored `.env` with the development client. The production backend reads its secret from the Render service's **Environment** page. Keep both secrets out of agent chat and terminal transcripts.

## Step 1: Create a Google Cloud project

1. Open [Google Cloud Console](https://console.cloud.google.com/).
2. Click the project picker at the top of the page.
3. Click **New project**.
4. Type a project name, for example `my-app`. Click **Create**.
5. Make sure that the project picker shows the new project.

Use a separate project for each app. For a public release, use separate projects for testing and production.

## Step 2: Set the branding

1. Open the menu, then **Google Auth Platform** > **Branding**. On an older console, the page is **APIs & Services** > **OAuth consent screen**. If Google asks, click **Get started**.
2. Type the **App name**. People see this name on the Google sign-in page.
3. Select the **User support email**.
4. Type your email under **Developer contact information**.
5. Set the brand details you want people to see. Google verifies public branding before it shows the app name or logo.
6. Click **Save** (or **Create**).

## Step 3: Choose the audience

1. Open **Google Auth Platform** > **Audience**.
2. Choose **Internal** if every user is in your Google Workspace or Cloud Identity organization. The Google Cloud project must belong to that organization. Use this setting for internal apps and for early testing with your team.
3. Choose **External** when someone outside the organization needs to sign in. Keep the test project in **Testing** while you validate the flow. If Google requires a test-user list for your scopes, add your testers under **Test users**.
4. For a public release, configure the production project as **External**. Click **Publish app** when it is ready for public sign-in.

In every mode, the generated app permits only the email addresses in its allowlist. Keep this list limited to your testers during testing.

The starter asks for `openid email`. These basic sign-in scopes do not require sensitive-scope verification. For a public app, allow time for Google to verify the consent screen brand. If you add sensitive or restricted Google API permissions, submit them in **Verification Center** and wait for Google approval before using them in production. See [Google's OAuth verification rules](https://developers.google.com/identity/protocols/oauth2/production-readiness/overview).

## Step 4: Create the OAuth client

1. Open **Google Auth Platform** > **Clients**.
2. Click **Create client**.
3. Set **Application type** to **Web application**.
4. Type a name, for example `my-app production`.
5. Leave **Authorized JavaScript origins** empty. The app sends no request to Google from browser JavaScript.
6. Under **Authorized redirect URIs**, click **Add URI** and type the redirect URI from the table below.
7. Click **Create**.

| Where the app runs | Redirect URI | Also set |
| --- | --- | --- |
| Render | `https://my-app.onrender.com/auth/callback` | Nothing. The app reads `RENDER_EXTERNAL_URL`. |
| Render with a custom domain | `https://app.example.com/auth/callback` | `[auth].app_base_url` in `config/render.toml` |
| Your computer, backend only | `http://localhost:8000/auth/callback` | Local default in `config/app.toml` |
| Your computer, with the Expo dev server | `http://localhost:8081/auth/callback` | `[auth].app_base_url` in `config/app.toml` |
| Your computer, with the Vite dev server | `http://localhost:5173/auth/callback` | `[auth].app_base_url` in `config/app.toml` |
| Railway | `https://<public URL>/auth/callback` | Assigned by Railway, or `[auth].app_base_url` in `config/railway.toml` |

The redirect URI must match exactly: `http` or `https`, the host, the port, and the path. A missing port or an extra `/` at the end gives the Google error `redirect_uri_mismatch`. Google can take a few minutes to apply a change.

Make **two clients**: one for the deployed app and one for your computer. Then the production secret stays on Render only.

## Step 5: Copy the client ID and the secret

Google shows the client ID and the client secret after you click **Create**.

1. Copy the **Client ID**. It ends in `.apps.googleusercontent.com`.
2. Copy the **Client secret**. Google shows the full secret only once. If you lose it, open the client, add a new secret, and disable the old one.
3. Keep both in a password manager until you finish the next step.

Type or paste each value yourself. Do not paste the secret into a chat with an agent.

## Step 6: Put the values in the app

### On Render

1. Open the Render dashboard, then the web service, then **Environment**.
2. Set these values:
   - `GOOGLE_CLIENT_ID`: the client ID.
   - `GOOGLE_CLIENT_SECRET`: the client secret.
3. Save the credentials.
4. Set `[auth].auth_allowed_emails` in `config/render.toml`. Separate the addresses with commas. Deploy the change. An older app uses `AUTH_ALLOWED_EMAILS` on its service.

Render made `SESSION_SECRET` when you applied the Blueprint. Do not change it unless you want to sign everybody out.

### On your computer

Edit `.env` in the app folder:

```bash
GOOGLE_CLIENT_ID=<the local client ID>
GOOGLE_CLIENT_SECRET=<the local client secret>
SESSION_SECRET=<at least 32 random characters>
```

For a new app, set `auth_allowed_emails` and `app_base_url` under `[auth]` in `config/app.toml`. Use the Vite URL if you registered it with Google. An older app uses `AUTH_ALLOWED_EMAILS` and `APP_BASE_URL` in its local `.env`.
Make a random `SESSION_SECRET` with this command:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Restart the backend after you change `.env`.

## Step 7: Test the sign-in

1. Open the app at the exact `APP_BASE_URL` address. On Render, open the service URL.
2. Click **Sign in with Google**. Select an account in `AUTH_ALLOWED_EMAILS`.
3. Open `/auth/session`, for example `https://my-app.onrender.com/auth/session`. It shows your `user_id`, for example `google:1234567890`.

## Step 8: Connect the CLI and the MCP server

The app's CLI and MCP server use an [agent key](google-auth-setup-guide.md#machine-access-agent-keys), not your Google sign-in. Get one with `login`. Run it in the app folder, on the computer where you use the CLI:

```bash
my-app login --api-url https://my-app.onrender.com    # add --write to ask for write access
```

1. The CLI shows a code and opens the approval page in the browser. Use `--no-browser` on a computer with no browser, and open the page yourself.
2. Type the code from your terminal on the page. Never type a code that somebody else sent you.
3. Check the request and click **Approve**. Tick the write box only if you want the key to change data.
4. The terminal prints your user ID and the key scopes. The CLI and the MCP server now work with no env vars. Restart a running MCP server.

No Render edit is necessary. To see or revoke your keys, run `my-app keys list`, or open `/auth/cli/keys/manage` in the browser. `my-app logout` revokes the key of this computer.

If `login` cannot work, the operator can make an env key instead. This is the break-glass path, a manual path for an emergency. See "Env keys" in the [Google auth design guide](google-auth-setup-guide.md#env-keys-the-break-glass-path).

## When sign-in fails

| What you see | Cause | Fix |
| --- | --- | --- |
| "Sign-in is not configured" or 503 `auth_not_configured` | A required setting is missing or invalid. | Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `AUTH_ALLOWED_EMAILS`, and `SESSION_SECRET` (32+ characters). On your computer, also set `APP_BASE_URL`. |
| Google error `redirect_uri_mismatch` | The redirect URI at Google is not exactly `<APP_BASE_URL>/auth/callback`. | Fix the URI in the Google client. Check `http`/`https`, the port, and the end of the path. |
| Google error `invalid_client` | The client ID or secret is wrong, or the secret is disabled. | Copy both values again from the same client. |
| Google page "access blocked" or "has not completed the Google verification process" | The account is outside an Internal audience, or Google limits the requested scopes in Testing. | Check **Audience** and the scope requirements. Add the test account if Google requires it. |
| Login page: "not on the list" | The email is not in `AUTH_ALLOWED_EMAILS`. | Add the email, then restart the service. |
| Login page: email not verified | Google has not verified the account's email. | Verify the email in the Google account. |
| Login page: "Sign-in did not finish" | The sign-in started on one address and ended on another, or a check failed. | Open the app at the exact `APP_BASE_URL` address, for example `localhost`, not `127.0.0.1`. Try again. |
| 400 `base_url_host_mismatch` | A proxy changes the host name, so it never matches `APP_BASE_URL`. | Set `APP_BASE_URL` to the address that people open. |

The generated app's `README.md` has the full table of failure responses, including the agent key errors.

## Checklist

- [ ] One Google Cloud project for this app.
- [ ] Branding: app name and support email. No logo.
- [ ] Audience: Internal for the organization, or External for outside accounts. For a public release, publish the production app and complete any required Google verification.
- [ ] A **Web application** client for production, with `<service URL>/auth/callback`.
- [ ] A second client for your computer, with `http://localhost:8000/auth/callback`, `http://localhost:8081/auth/callback` (Expo), or `http://localhost:5173/auth/callback` (Vite).
- [ ] The Google credentials are set on Render. The deployed app has a sign-in allowlist.
- [ ] The local credentials and `SESSION_SECRET` are in `.env`. The local app has its own origin and allowlist.
- [ ] Sign-in works, and `/auth/session` shows your `user_id`.
- [ ] `my-app login` works, and `my-app items list` runs with no env vars.

## Keep it safe

- Use one Google client for each app. A shared client lets one app's ID tokens pass another app's audience check.
- To rotate the secret: add a new secret in the Google client, set it on Render, then disable the old secret.
- To remove a person: remove the email from the app allowlist. This also stops the person's login keys. Then remove every `AGENT_CREDENTIALS` entry for that person. The allowlist does not apply to env keys.
