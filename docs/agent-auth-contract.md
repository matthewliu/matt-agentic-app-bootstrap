# Machine Auth Contract for CLI and MCP

Agreed on 2026-11-10 between the CLI and MCP lead (branch `feat/fastapi-cli-mcp`) and the Google auth lead (branch `feat/google-auth-defaults`). This file is the single record. A chat message does not change it. A change needs an edit to this file that both leads accept.

Changed on 2026-11-28: Google-mode apps get a browser login for the CLI. Matthew approved this contract change ("option A") on 2026-11-28. His approval stands in for the acceptance of both leads. See "Browser login for the CLI (2026-11-28)" below.

## Scope

This contract covers how the generated per-app CLI and MCP server authenticate to the generated app's own HTTP API.

Google sign-in is for people in a browser only. The API never accepts a Google ID token or a Google access token as a machine credential.

## Template answer

- Copier answer: `auth_provider`. Values: `google` or `logto`. Default: `logto`.
- `create-app` passes `google` unless `--auth-provider logto` is given. The legacy Railway flags (`--no-railway` or `--railway-workspace` without `--deploy-target`) still select `logto`.
- `copier update` on an old app keeps `logto`, so its auth does not change.

## Logto mode (`auth_provider == logto`)

No change from the current template.

- The client gets an access token from Logto with the OAuth 2.0 client credentials grant.
- Client env: `<APP>_API_URL`, `<APP>_LOGTO_ENDPOINT`, `<APP>_API_RESOURCE`, `<APP>_M2M_APP_ID`, `<APP>_M2M_APP_SECRET`, `<APP>_USER_SUB`, optional `<APP>_M2M_SCOPES`.
- Request headers: `Authorization: Bearer <access token>` and `X-<APP>-Actor-Sub: <actor>`.
- The server checks the actor against `<APP>_M2M_ACTOR_SUBS`.

## Google mode (`auth_provider == google`): agent key

The machine credential is an agent key for one app. An agent key comes from one of two sources:

- **Login key (the usual path).** The person runs `<app> login` and approves in the browser. The server stores the key hash in the app database. See "Browser login for the CLI (2026-11-28)".
- **Env key (the break-glass path).** The operator makes the key with the operator tool and adds its hash to `AGENT_CREDENTIALS`. "Break-glass" means a manual path for when the usual path does not work. The rules in "Credential", "Client", and "Server" below were written for env keys. They stay true for env keys.

### Credential

- Format: `agk.<key_id>.<secret>`.
- `key_id` matches `^[a-z0-9][a-z0-9-]{0,31}$`.
- `secret` is 32 random bytes in URL-safe base64 with no padding: 43 characters, no dot.
- The key is bound to one actor. The actor is the human's user ID, `google:<google sub>`.
- For an env key, the operator gets the actor value from `GET /auth/session` (field `user_id`) after the person signs in once with Google. A login key gets its actor from the person who approves the login.

### Client (owned by the CLI and MCP lead)

- Env: `<APP>_API_URL`, `<APP>_USER_SUB`, and one key source. After `<app> login`, the config file supplies all three, and no env var is necessary. "Client key sources and the config file" below gives the full order.
- Preferred key source: `<APP>_AGENT_KEY_FILE`, the path of a key file. The client reads the file and strips one trailing newline. The key then never passes through a shell or a model context.
- Fallback key source: `<APP>_AGENT_KEY`, the key itself. The client uses it only when `<APP>_AGENT_KEY_FILE` is not set.
- When `<APP>_AGENT_KEY_FILE` is set, the client never falls back to `<APP>_AGENT_KEY`. A missing file, an unreadable file, a file that group or other users can read, or bad content gives exit code 5.
- Request headers: `Authorization: Bearer agk.<key_id>.<secret>` and `X-<APP>-Actor-Sub: <APP>_USER_SUB`.
- The client checks the key format and the presence of `<APP>_USER_SUB` before any network call. A missing or bad value gives exit code 5 and error code `misconfigured`.
- The client never writes the key to output, logs, or error messages.
- `get_token()` returns the key. `invalidate()` does nothing. There is no token exchange.

### Server (owned by the Google auth lead)

- Env: `AGENT_CREDENTIALS`, a JSON list of entries: `{"id": "<key_id>", "sha256": "<64 hex chars of sha256(secret)>", "actor": "google:<sub>", "scopes": ["read"] or ["read", "write"], "expires": "YYYY-MM-DDTHH:MM:SSZ"}`. `expires` is optional. It is an exact UTC instant, only in this form, and the `Z` is required. The key is valid while now is before `expires`. At or after that instant the server returns 401 `agent_credential_expired`.
- These make the whole setting invalid: a duplicate `id`, a duplicate `sha256`, an unknown field, a bad `id`, `sha256`, `actor`, `scopes`, or `expires` value, or a value that is not a list. The server then returns 503 `agent_credentials_invalid` for every Bearer request. Browser sign-in still works.
- The server stores only hashes. It compares with `hmac.compare_digest`. Logs hold the key ID, the actor, and the decision. They never hold the key.
- When an `Authorization` header is present, that header alone decides. The session cookie is ignored on that request. A failure never falls back to the cookie. In an Expo app, a `Bearer mbl1.` header is a native app credential and never acts as an agent key.
- Agent-key requests skip the CSRF check.
- Scope `read` allows GET, HEAD, and OPTIONS. POST, PUT, PATCH, and DELETE need `write`. The default is read only.
- Success claims: `{"sub": "<actor>", "auth_method": "agent_key", "agent_key_id": "<key_id>", "scopes": [...]}`. Data lands under the same user ID as the person's browser session.
- Operator tool: `python -m app.auth.agent_keys new --id <id> --actor google:<sub> --out <key-file> [--write] [--expires YYYY-MM-DDTHH:MM:SSZ]`.
- The tool creates `<key-file>` with exclusive create and mode 0600. It refuses a path that exists and a symlink.
- The tool never prints the key. Its stdout is one JSON object: `{"key_file": "<path>", "entry": {id, sha256, actor, scopes, expires?}}`. There is no option that shows the secret.
- Agents must not print or read the key file into their context (for example with `cat`).
- Name key files `<id>.agent-key`. The generated `.gitignore` ignores `*.agent-key`.
- Revocation of an env key: remove the entry from `AGENT_CREDENTIALS`. Render restarts the service. A login key has other revocation rules (see "Two revocation rules").
- Rotation of an env key: add a new entry, switch the client, then remove the old entry.

### Errors (`detail` strings)

Since 2026-11-28, the table "Bearer request decision order" below gives the errors and their order. It replaces the table that was here.

Removed on 2026-11-28: 401 `machine_auth_not_configured`. A Google-mode app always has database keys, so an empty `AGENT_CREDENTIALS` no longer means that machine access is off. An unknown key now gets 401 `invalid_agent_credential`, also when `AGENT_CREDENTIALS` is empty. This is the only change on the break-glass path.

The client copies each `detail` string into its `error_code`.

## Browser login for the CLI (2026-11-28)

This section adds to the Google-mode rules above. Logto mode does not change.

`<app> login` gets an agent key through a browser approval. The flow has the shape of the OAuth 2.0 device authorization grant (RFC 8628). In that grant, a device shows a short code, and a person approves the code in a browser.

![How CLI login works: the CLI starts a login and shows a code, the person types the code on the approval page and approves, and the CLI polls until the app API returns the new key once.](diagrams/cli-login-sequence.svg)

### Login steps

1. The CLI sends `POST /auth/cli/start` with no auth. The body has `client_name` (the host name), `key_name`, and `scopes` (`["read"]` or `["read", "write"]`). Names are 1 to 64 printable characters.
2. The response has `device_code` (a secret, only for polls), `user_code` (`XXXX-XXXX`), `verification_uri` (`<base URL>/auth/cli/approve`), `expires_in` (600 seconds), and `interval` (5 seconds).
3. The CLI checks the response before it shows anything. The `verification_uri` must have the same origin as the API URL that the CLI uses, the path `/auth/cli/approve`, and no user name, query, or fragment. The `user_code` must have the `XXXX-XXXX` shape, with letters from `BCDFGHJKLMNPQRSTVWXZ`. If the URL check fails, the CLI exits with code 3 and `untrusted_verification_uri`. If the code check fails, it exits with code 3 and `invalid_response`. In both cases it prints no code and no URL, opens no browser, and does not poll. The server builds the URL from its base URL (`APP_BASE_URL`, else `RENDER_EXTERNAL_URL`). So an app on a custom domain needs `--api-url https://<custom domain>`. This check stops a direct relay of the real approval URL only. A false API can still redirect its own `/auth/cli/approve` to the real page. So the CLI prints the expected host, and the approval page shows its own address for the person to compare (see `docs/SECURITY.md`).
4. The CLI shows the code and the URL. It opens the browser unless `--no-browser` is given.
5. The person signs in with Google and opens `/auth/cli/approve`. The page ignores a `user_code` in the URL. The person types the code from the terminal.
6. The page shows the request: the code, the scopes, the request age, and the key name and host name in a block labeled "reported by the device, not verified".
7. The person chooses Approve or Deny. Write scope needs a tick in an unticked box. The person can always reduce the scope to read.
8. The CLI polls `POST /auth/cli/token` with `{"device_code": ...}`. After approval, the server makes the key and returns it one time.
9. The CLI saves the key and the config file. Then it checks the key with one `GET /auth/session` call.

The server makes the key at the token exchange, not at approval. So no plain key waits in the database.

### Endpoints

| Endpoint | Auth | Success | Errors |
|---|---|---|---|
| `POST /auth/cli/start` | None | 200 with the codes. `Cache-Control: no-store`. | 422 bad body. 429 `rate_limited`. 429 `too_many_pending_requests`. |
| `POST /auth/cli/token` | None | 200 with `key`, `key_id`, `actor`, `email`, `scopes`, `expires_at`. `Cache-Control: no-store`. | 400 device-flow errors (next table). 429 `rate_limited`. 503 `agent_credentials_invalid`. |
| `GET /auth/cli/approve` | Signed-in person on the allowlist | HTML code form | Not signed in: redirect to sign-in. Authorization header: 400. |
| `POST /auth/cli/approve` | Signed-in person on the allowlist, form CSRF token | HTML page. The form field `action` is `lookup`, `approve`, or `deny`. | 403 form refused. 404 no login for that code (counts as a wrong code). 409 the login for that code is already decided or expired (does not count). 429 too many wrong codes. |
| `GET /auth/cli/keys` | Agent key, or session | `{"keys": [...]}`: the caller's keys | Bearer errors. |
| `DELETE /auth/cli/keys/{key_id}` | Write key, or session with `X-CSRF-Token` | 204 | 403 `missing_scope` for a read key. 404 `key_not_found`. 409 `key_managed_by_env`. |
| `POST /auth/cli/logout` | Agent key, any scope | 204: the key revokes itself | 400 `agent_key_required` without a key. 409 `key_managed_by_env`. |
| `GET /auth/cli/keys/manage` | Signed-in person on the allowlist | HTML list of the person's keys, with Revoke buttons | Not signed in: redirect to sign-in. |

Every route returns 503 `auth_not_configured` while a required sign-in setting is missing. The key list also holds the caller's `AGENT_CREDENTIALS` entries, with `created_via: "env"`. These rows are read-only. Login keys have `created_via: "cli-login"`.

A key revokes itself with `POST /auth/cli/logout`, also when the key has read scope only. To revoke another key, a caller needs a write key or a browser session. So a stolen read key cannot revoke the person's other keys.

### Device-flow errors

`POST /auth/cli/token` returns these errors as HTTP 400 with the body `{"detail": "<code>", "error": "<code>"}`. The `detail` field works with this app's client. The `error` field works with RFC 8628 clients.

| `error` | Cause | Client action |
|---|---|---|
| `authorization_pending` | The person has not approved or denied yet. | Poll again after the interval. |
| `slow_down` | A poll came sooner than the interval minus one second. The server adds 5 seconds to the interval of this login. | Add 5 seconds to the wait, then poll again. |
| `access_denied` | The person chose Deny, or the approving account left `AUTH_ALLOWED_EMAILS` before the poll. No key is issued. | Stop. |
| `expired_token` | The login is more than 10 minutes old. | Stop. Run `login` again. |
| `invalid_grant` | The device code is unknown, or the key was already returned. A device code and a user code work one time. | Stop. Run `login` again. |

### Login keys in the database

- The `agent_keys` table holds each login key: key ID, name, the sha256 of the secret, actor (`google:<sub>`), email, scopes, `created_at`, `expires_at`, `last_used_at`, `revoked_at`, and `created_via`.
- A login key ID is `cli-` plus 12 random lowercase base32 characters. The server draws again if the ID is already used by an env key or a database key.
- A login key expires after 365 days. The setting `CLI_KEY_TTL_DAYS` changes this. It accepts 1 to 3650. Another value makes every protected route return 503 `auth_not_configured`.
- `last_used_at` is written at most every 5 minutes for each key.
- The `cli_login_requests` table holds each login: the sha256 of the device code and of the user code, the state, scopes, names, approver, and an HMAC of the requester IP address. An HMAC is a hash made with a secret key. Here the key is `SESSION_SECRET`.
- The server never stores a key, a device code, or a user code as plain text. No log line holds them.

### Bearer request decision order

This table replaces the earlier Errors table. The server checks each row in order. The first failure decides.

In an Expo app, a header that starts with `Bearer mbl1.` is a native app credential, not an agent key. After row 1, it goes to the native check and skips rows 2 to 10. See "Native app sign-in" in `docs/SECURITY.md`.

| Order | Check | Failure |
|---|---|---|
| 1 | Sign-in settings complete | 503 `auth_not_configured` |
| 2 | `AGENT_CREDENTIALS` parses | 503 `agent_credentials_invalid` |
| 3 | Header has the `agk.<id>.<secret>` shape | 401 `invalid_agent_credential` |
| 4 | ID in `AGENT_CREDENTIALS`: the env hash matches. Other ID: a database row exists and its hash matches. | 401 `invalid_agent_credential` |
| 5 | Database key not revoked | 401 `agent_credential_revoked` |
| 6 | Not expired (env `expires`, or database `expires_at`) | 401 `agent_credential_expired` |
| 7 | Database key email is in `AUTH_ALLOWED_EMAILS` | 403 `not_allowed` |
| 8 | Actor header present | 403 `missing_actor_sub_header` |
| 9 | Actor header equals the key actor | 403 `actor_mismatch` |
| 10 | A write method needs `write`. Only `POST /auth/cli/logout` skips this check. | 403 `missing_scope` |

- **Env keys win on an ID match.** If the key ID is in `AGENT_CREDENTIALS`, only the env entry decides. The server does not also look in the database.
- **`agent_credential_revoked`** tells nothing to an attacker. The hash must match first (order 4).
- **`not_allowed`** applies to login keys only. A login key carries the email of the person who approved it. The server checks that email on every request. If the check cannot run, the request fails.
- **`machine_auth_not_configured`** is not returned in Google mode any more. See "Errors" above.

### Two revocation rules

- **Login key.** It stops on the next request when one of these occurs: the person runs `<app> logout` or `<app> keys revoke <id>`, the person clicks Revoke on `/auth/cli/keys/manage`, the key expires, or the operator removes the person's email from `AUTH_ALLOWED_EMAILS`. No restart is necessary.
- **Env key.** It has no email, so the allowlist does not apply to it. It works until the operator removes its entry from `AGENT_CREDENTIALS`. Revoking an env key through the API or the manage page returns 409 `key_managed_by_env`.

To end a person's access fully, remove the email from `AUTH_ALLOWED_EMAILS`. Also remove every `AGENT_CREDENTIALS` entry whose `actor` is that person.

### Client key sources and the config file

- The config file is `$XDG_CONFIG_HOME/<app>/config.toml`. When `XDG_CONFIG_HOME` is not set or is not an absolute path, the file is `~/.config/<app>/config.toml`. The folder has mode 0700. The file has mode 0600.
- The config file holds `api_url`, `user_sub`, `key_id`, and `key_file`. It never holds a key.
- Each key has its own file, `<key_id>.agent-key`, mode 0600, in the same folder. The client refuses a key file that group or other users can read.
- Key source order for data commands: `<APP>_AGENT_KEY_FILE` (env), then `<APP>_AGENT_KEY` (env), then `key_file` from the config file. When `<APP>_AGENT_KEY_FILE` is set, the client never falls back to another source.
- `<APP>_API_URL` and `<APP>_USER_SUB` from env override the config values.
- **Origin binding.** The client sends a config-file key only to the origin of the config `api_url`. An origin is the scheme, host, and port of a URL. If `<APP>_API_URL` names another origin, every command that would send the config-file key exits with code 5 and error code `api_url_mismatch`. It sends no request.
- `login`, `logout`, and the check after `login` act on the config-file key only, never on an env key. `login` warns when `<APP>_AGENT_KEY_FILE` or `<APP>_AGENT_KEY` is set, because data commands then use that key and not the new one.
- `login` refuses a plain `http` URL, except for `localhost` and `127.0.0.1`. It opens the browser only for `https`, or for `http` on those two hosts.
- A second `login` gets a new key first and checks it with `GET /auth/session`. Only after that check passes does it revoke the old key, at the old `api_url` only. It deletes the old key file only when that revoke returns success or 401. Otherwise it warns and keeps the file.
- After `logout`, a data command with no env key exits with code 5 and a message that names `login`.
- An error message about the config names the config path that the client searched.

### Limits

- Per client IP address: 10 starts per minute and 60 polls per minute. These limits are in process memory. They reset on deploy.
- Waiting logins: at most 5 for each client IP address and 500 for each app. These counts are rows in the database, so they survive a restart.
- Wrong codes on the approval page: at most 10 in 10 minutes for each signed-in person.
- The setting `CLIENT_IP_HEADER` names the header that holds the client IP address. The Render Blueprint sets `cf-connecting-ip`. When the setting is empty, the app uses the socket address. The app never reads `X-Forwarded-For`. `docs/SECURITY.md` gives the risks.

## Delivery

- The Google auth PR adds the server path and its HTTP tests.
- The CLI and MCP PR adds the client path, its tests against these error strings, and an end-to-end test of a generated Google app through the CLI and the MCP server.
- The CLI and MCP PR is stacked on the Google auth branch, so the end-to-end test runs with both changes and does not skip.
- The run record names both commit identities.
- Neither PR claims that the Google-default CLI and MCP path works until both PRs merge.
