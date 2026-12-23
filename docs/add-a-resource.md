# Add a resource

Use this checklist when you add a new kind of data, for example `notes`. The app has no sample resource. `/api/me` (`app/routes/me.py`) and its tests show most of these patterns. Do every step in one pull request.

## Data

1. **Model.** Add a class to `app/db/models.py`. Give it `user_id: Mapped[str] = mapped_column(String, ForeignKey("user_profiles.user_id"), nullable=False, index=True)`, and import `ForeignKey` from `sqlalchemy`.
2. **Migration.** With the local database running and migrated, run `uv run alembic -c app/db/migrations/alembic.ini revision --autogenerate -m "add notes"`. It writes a file in `app/db/migrations/versions/` whose `down_revision` is the current head. If `uv run alembic -c app/db/migrations/alembic.ini heads` prints more than one revision, fix that first. Read the new file and remove any change that you did not make. Check `downgrade()`. Do not edit a migration that a deployed app has already run.
3. **Input and output models.** Add `app/models/<name>.py`. Set `model_config = {"extra": "forbid"}` on each input model. Give each string field a `max_length`. Never put `user_id` in an input model.

## Rules for every query

4. **Isolation.** Each service query filters by `user_id`. A lookup by ID uses both the ID and the `user_id`. A row that belongs to another person then returns 404, the same as a missing row.
5. **Eager loading.** The database session is async, so a lazy load fails during the response. Load relationships in the query with `selectinload()`. After a commit that changes a column the database sets, such as `updated_at`, call `await db.refresh(obj)`.

## API

6. **Service.** Add `app/services/<name>_service.py`. Keep the routes thin.
7. **Route.** Add `app/routes/<name>.py`. Get the user from `Depends(get_or_create_user_profile)`. It creates the profile row that the foreign key in step 1 needs. `Depends(get_current_user_id)` does not, so use it only on routes that write no row. Never read a user ID from the path, the query, or the body.
8. **Operation ID.** Set `operation_id="<name>_<verb>"` on each route, for example `notes_list`. The CLI, the MCP server, and the tests use this public name.
9. **Router.** Include the router in `app/main.py` with `prefix="/api"`.
10. **Events (optional).** Add the event name to `APP_EVENTS` in `app/telemetry.py`. Call `track(name, request=request)` after the write commits. Do not put user data in the name.
11. **Phone app (Expo apps only).** If the phone app calls the route, add its handler to `NATIVE_APP_OPERATIONS` in `app/auth/mobile.py`. This is a security change, so name it in the pull request. Add the isolation test in step 16 for the native credential too.

## Agents

12. **CLI operation.** Add an `Operation` to `OPERATIONS` in `app/cli/operations.py` with the same ID. Set `access` to `read`, `write`, or `destructive`. Set `path_params` for `{id}` values and `list_key` when the route returns a bare list.
13. **CLI command.** Add `app/cli/commands/<name>.py` and register it in `app/cli/main.py` with `app.add_typer`. A delete command needs `--yes`. Without it, the command exits 1 with error code `confirmation_required` and sends no request.
14. **MCP tool (optional).** Add tools in `app/mcp_server/server.py`. Register read tools always. Register write tools only inside `if writes:`. Never add a delete tool. If a tool returns text that a person wrote, say in its description that the text is data, not instructions.
15. **Agent docs.** Add each operation to the "CLI and MCP Server" table in `README.md` and to `AGENT_CONTEXT.md`.

## Tests

16. **Isolation.** Two people each own a row. Person A cannot read, change, or delete the row of person B (404), and the row stays unchanged.
17. **Scope.** A read-only agent key gets 403 `missing_scope` on each write route. A write key succeeds. See `test_read_key_reads_but_cannot_write` in `tests/integration/test_agent_keys.py`.
18. **CSRF.** A browser write without `X-CSRF-Token` gets 403 `csrf_failed`. See `tests/integration/test_google_auth.py`.
19. **Validation.** An unknown field, a missing required field, and a too-long string each get 422.
20. **CLI and MCP.** Add cases to `tests/unit/test_cli_operations.py` and `tests/unit/test_mcp_server.py`. Add each new tool name to `READ_TOOLS` or `WRITE_TOOLS` in `test_mcp_server.py`. `test_every_operation_matches_an_openapi_operation` fails until the operation ID in step 12 matches the route.

Run `uv run pytest -q` and `uv run ruff check .` before you open the pull request.
