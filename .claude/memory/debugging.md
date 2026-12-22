# Debugging Gotchas

## PyJWKClient SSL on macOS
PyJWKClient uses urllib (not requests) internally. On macOS, this causes SSL certificate validation failures. Fix: `ssl.create_default_context(cafile=certifi.where())` passed to PyJWKClient constructor.
Source: a past review record

## requests.Session.timeout Is Non-Functional
Setting `session.timeout = 30` does NOT work — the `timeout` attribute on `requests.Session` is silently ignored. Must pass `timeout=30` on every individual `session.get()` / `session.post()` call.
Source: a past review record

## bash 3.2 on macOS
macOS ships with bash 3.2. No `declare -A` (associative arrays), no `readarray`, no `mapfile`. Use temp files or grep-based lookups for state management in shell scripts.
Source: a past review record

## Copier Venv Binary Path
`copier` installed in a venv must be invoked via full path (`.venv/bin/copier`) in subprocess calls. The system PATH does not include the venv by default.
Source: a past review record

## Env Var Naming Specificity
Use purpose-specific names like `GOOGLE_CLIENT_ID` instead of generic `CLIENT_ID`. When multiple apps share an environment, generic names cause silent collisions.
Source: a past review record
