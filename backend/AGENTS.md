# Backend contribution guidance

Follow the existing architecture and conventions before introducing new patterns.

Use American English everywhere: in identifiers, comments, docstrings, test IDs, documentation, commit messages, issues, pull request descriptions and review comments (e.g. `behavior`, not `behaviour`).

## Architecture and dependencies

- Keep straightforward database access in the route or existing domain module. Do not introduce repository, service, or unit-of-work layers merely to wrap SQLAlchemy calls.
- Put genuinely reusable domain rules in a focused backend module rather than duplicating them across routes.
- Use FastAPI's OpenAPI document as the source of truth for frontend API types. Regenerate them with `just gen-types` from the repository root; do not edit `frontend/src/generated/` manually.
- Manage Python dependencies and the lockfile with `uv` commands such as `uv add`; do not edit tool-managed dependency entries manually.
- Configuration is loaded from the repository-root `.env`. When adding a required setting, also update the root `.env.example`, which is validated by a meta-test and inform the user of the change so that they can also edit the `.env` file (or ask them whether you should edit it for them if you have the required data).

## Python and typing

- Use modern Python syntax supported by the project's minimum Python version.
- Prefer PEP 695 `type` statements for named type aliases.
- Prefer reusable `Annotated` types with Pydantic validators when validation belongs to a semantic type rather than a specific model field.
- Use `NamedTuple` for small immutable data carriers that do not need dataclass behavior.
- Model a fixed set of named values as a `StrEnum` with `auto()` members rather than as a union of string literals.
- Represent durations as `datetime.timedelta` rather than as plain numbers with the unit in their name. Where an API expects a number of seconds, pass `total_seconds()`, **not** `seconds`, which is only the seconds component of the duration.
- Mark classes that are not intended for inheritance with `@final`.
- Do not add redundant `Final` annotations to module-level `SCREAMING_SNAKE_CASE` constants; Pyright already treats those names as constants.
- Use `Final` for local variables that are not re-assigned. Note that this is not possible inside loops.
- When trying to write long string literals that exceed the allowed maximum line length, split them across multiple lines, but *do not* use implicit concatenation. Instead, use the `+` operator.
- Wrap a string concatenation that spans several lines in its own parentheses, so that its continuation lines don't look like further arguments, e.g. `description=("..." + "...")` with one operand per line. This isn't needed if the concatenation already is the only content of enclosing parentheses, such as the single argument of a call. Existing violations are tracked in #490.
- Only use `f`-strings if they actually use string interpolation.
- Prefer `f`-strings over concatenating strings with `+` when text is combined with computed values, even if it looks unusual, e.g. `f"de, {'x' * 2044}"` instead of `"de, " + "x" * 2044`. Splitting long literals with `+` stays as described above.
- Split function calls with many and/or long arguments across several lines, with one argument per line.
- End argument lists, parameter lists and collection literals that span several lines with a trailing comma, so that the formatter keeps one element per line instead of joining them.
- Don't give nested functions a name with a leading underscore. They can't be accessed from outside their enclosing function anyway, so the underscore would suggest a distinction that doesn't exist. Existing violations are tracked in #443.
- Put imports at the top of the module. Avoid local imports inside functions or methods unless they are really needed, e.g. to break an import cycle or to defer an expensive or optional import.
- Comments on definitions such as constants, functions or classes explain what the defined thing is or means. Don't describe where or how it is used, or what else must change along with it: such notes go stale when the code that uses it changes.
- Documentation of a parameter says what the parameter means and what its value causes inside the function. Don't describe how the call site has to choose the value: such notes go stale when the call site changes, and the function can't enforce them anyway.
- Don't treat `Optional[T]` as being semantically equal to `T | None`: `Optional[T]` means that the value might be *missing* while `T | None` means that `None` is a meaningful value of its own.
- Assign intentionally ignored non-`None` return values to `_`; Pyright's `reportUnusedCallResult` is enabled.
- Don't use terms from other parts of the stack, such as the frontend's tooling, without explaining them. Choose a plain wording, or add a comment that says what the thing is, because backend developers can't be expected to know it.
- Don't silence naming lints such as `N815` with `noqa` comments for fields that mirror external camelCase data. Name the fields in snake_case and let Pydantic map them, e.g. with `ConfigDict(alias_generator=to_camel)`.
- Keep type-ignore comments as narrow as possible and include the specific Pyright diagnostic. Do not use blanket file-level ignores to work around untyped dependencies.
- Give names that are only used inside their own module and its tests a leading underscore. Tests import or access them with `# type: ignore[reportPrivateUsage]`, which also documents that only tests use them outside the module (e.g. `_is_valid_redirect_url` in `src/test/test_auth.py`).
- Do not rely on type-checking-time-only checks. Guard them with real runtime type checks where possible. Therefore, avoid `cast`s unless absolutely necessary. Wrap untyped external code using typesafe wrappers where possible.

## API models

- Keep request and response contracts precise so the generated frontend client receives accurate types.
- Document API models for the OpenAPI document: give each model a docstring and each field a `Field(description=...)`.
- Model fields that must be present or absent together as one nullable nested object, rather than as independently nullable fields.
- Follow the existing API-version suffix convention for generated request and response model names.
- Define request and response payloads as Pydantic models and return those models from route functions rather than ad-hoc dictionaries.
- For expected HTTP errors, define a versioned response model, document it in the route's `responses`, and raise it through `create_http_exception`.
- Until said otherwise, stay on v1 of the API, even when making breaking changes. But ensure that the frontend follows along (this is a monorepo).

## FastAPI routes

- Define module routers as `ROUTER` and include new v1 routers in `backend.routes.v1_api`.
- Use `Annotated[..., Depends(...)]` for dependencies.
- Give every content element that a client may need on its own (e.g. a speaker profile) its own route, even if a larger response such as a whole event already contains it. Clients can then fetch a single element, e.g. in another language, without refetching its parent.
- Give every versioned API endpoint an explicit summary, description where useful, status code, return annotation, and `operation_id`. Versioned API operation IDs must end in `v<digits>`.
- Every explicitly documented response must provide a response model. The route metadata and response-model naming rules are enforced in `src/test/test_meta.py`.

## Persistence and migrations

- PostgreSQL is the authoritative database. Do not design behavior around SQLite-specific semantics.
- Use the shared asynchronous SQLAlchemy session dependency and explicit transaction boundaries. Use `flush()` when a generated identifier is needed before the surrounding transaction is committed.
- Database timestamps are stored as `timestamptz` holding UTC. Use `utc_now()` or other timezone-aware UTC datetimes; never write naïve datetimes.
- Keep SQLModel table definitions in `backend.models.tables`, with explicit table names and `@final` on concrete table models.
- Every schema change requires an Alembic migration. Create revisions through `just backend-migration <message>` from the repository root (or the equivalent Alembic command), then review the generated operations.
- Changes to Python enums whose values are stored in the database require a matching migration that updates the check constraints.
- Define data that changes over time as a `VersionedEntity` in `backend.models.tables`, as described in `../docs/versioned-data-and-concurrency-design.md`. Its revisions are append-only: add a new revision with `backend.revisions.add_revision` instead of updating or deleting one.
- Routes read versioned entities only through their views and query helpers, never from a revision table or a child table directly. `src/test/test_meta.py` checks this.

## Authentication and security

- Preserve the separation between `User` and `Account`: users may be virtual and have no login-capable account. External identity linkage uses the unique ZITADEL subject, never email or username.
- Normal requests authenticate against the local database session. Do not persist OIDC access/ID tokens or call ZITADEL introspection on every request.
- Session and browser secrets must come from a cryptographically secure generator. Store bearer tokens only as hashes and use constant-time comparison for secrets.
- Preserve all `__Host-` cookie requirements, including on deletion: `Secure`, host-only (no `Domain`), and `Path=/`. Keep authentication cookies `HttpOnly` with the established `SameSite` policy.
- OIDC login transactions are single-use and must be consumed before validation completes so failed or replayed callbacks cannot reuse them. Keep externally visible transaction errors deliberately generic.
- State-changing requests are protected against CSRF by a dependency of the whole application. Document its 403 response (`CsrfProtectionResponseV1`) on every state-changing route. `src/test/test_meta.py` checks this.
- Before changing login, logout, session, redirect, or CSRF behavior, read `../docs/authentication-session-design.md` and preserve its security decisions unless the task explicitly changes them.

## Logging and generated files

- Use the typed `backend.logging` façade and generated log-event models rather than Python's standard logging API or unstructured messages.
- Never log PII such as names, email addresses, or IP addresses. Prefer opaque identifiers and aggregate values.
- `../logging-schema/main.tsp` is the source of truth for log events. Do not edit `backend/logging/events_gen.py` manually; update the TypeSpec schema and run `just gen-log-models` from the repository root.

## Tests

- Add focused unit tests alongside the existing `src/test/test_*.py` modules. Direct async function tests with `Mock(spec=AsyncSession)` and `AsyncMock` for awaited methods are an established pattern.
- Mark tests that need the running stack or real PostgreSQL with `pytest.mark.integration`. The integration suite expects the local backend to be reachable and uses Testcontainers for an isolated migrated database where appropriate.
- Keep seeded development and integration data deterministic by using the supplied seed and local random generator.
- Preserve or improve the configured branch-coverage threshold; do not exclude new application code merely to satisfy coverage.

## Verification

- Run `uv run poe check` for formatting, linting, and type checking.
- Run `uv run poe test` when the required local integration services are available.

## Pull requests

- Open pull requests as drafts. Open a pull request that is ready for review only if you were explicitly granted an exception.
