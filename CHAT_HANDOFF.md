# Chat handoff: Financial Decision Engine ("Know before you spend")

> Paste or attach this file at the start of a new chat. It records where the
> project stands after **Milestone 3** and how the previous chat worked, so the
> next milestone can start without re-deriving anything.
> Written 2026-12-14. The repository itself is the source of truth; when this
> file and the code disagree, trust the code and `docs/`.

## 1. Project in one paragraph

Monorepo at `P:\Claude.env\Financial Decision Engine` (Windows 11, **not a git
repository**; nothing has ever been committed or pushed). FastAPI + SQLAlchemy
2.1 + Alembic backend on **PostgreSQL 16 only**, with Supabase used **only for
Auth** (JWTs verified locally against JWKS). React 19 + Vite + TypeScript +
Tailwind frontend. INR only. Every user-owned table lives in schema `app`, has
`ENABLE` + `FORCE ROW LEVEL SECURITY`, and one fail-closed owner policy for
`fde_rls_user`.

## 2. Milestone status

| Milestone | Status |
|-----------|--------|
| M0: Architecture v1.3 + v1.3.1 Addendum, ADR-0001..0010 | Frozen. The two architecture source files are **ABSENT** from the repo (`docs/architecture/README.md` records the gap) |
| M1: Repository foundation | Done, verified locally on PG 16.16 |
| M2: Auth, `user_profiles`, RLS, `GET`/`PATCH /api/v1/me` | Done, verified (238 backend / 44 frontend tests at the time) |
| M3: Accounts, categories, balance snapshots | **Done, verified 2026-12-14**: 400 backend tests, 74 frontend tests, live smoke |
| M4–M12 | Not started |

Acceptance tests **AT-01 to AT-54 are all NOT RUN** and must stay marked that
way until actually executed. Never fabricate results.

Never verified anywhere: GitHub Actions (nothing pushed), Docker Compose path
(no Docker on this machine), browser sign-in against a real Supabase project
(no credentials).

## 3. How the user works (keep doing this)

- Each milestone arrives as a long pasted brief with **STRICT BOUNDARIES**.
  Implement only that milestone. Standing rules from every brief so far:
  - Do **not** commit or push.
  - Do **not** alter `infra/postgres/init-roles.sh`.
  - Never hardcode or commit passwords, real `.env` files or secrets; never log raw JWTs.
  - CORS rejects wildcard origins.
  - PostgreSQL 16 only, never SQLite, for integration tests.
  - Browser uses Supabase strictly for Auth; never query tables from the browser.
  - Keep unexecuted `AT-*` tests marked **NOT RUN**; do not fabricate results.
- Run every check against a **real PostgreSQL 16.16** server and capture the
  **complete unedited output** into logs.
- **Gates**
  - Backend (in `backend/`): `uv run ruff check .`, `uv run ruff format --check .`,
    `uv run mypy`, `bash infra/postgres/run-migrations.sh upgrade head` (from the repo root; since M4), `uv run pytest -v`.
  - Frontend (in `frontend/`): `npm run lint`, `npm run typecheck`, `npm test`,
    `npm run build`.
- **Report format the user expects** at the end of a milestone:
  1. Added/changed files.
  2. Unified diff of the key files (saved in full to the scratchpad).
  3. Complete unedited output of all checks.
  4. Confirmation that PG was stopped and scratch cleaned up (keeping the `pg16` binaries).
  5. Updated `docs/PROJECT_STATUS.md`.

  Also: list every deviation from the brief honestly, and update
  `docs/DATA_MODEL.md`, `API_CONTRACTS.md`, `SECURITY_PRIVACY.md`,
  `TEST_STRATEGY.md`, `PROJECT_STATUS.md` (and `ci.yml` if needed).

## 4. Local verification environment

- Toolchain: Python 3.12.16 via `uv`; Node 24 / npm 11. Git Bash is available.
- **PG 16.16 binaries** (official EDB Windows zip, already extracted, *do not
  re-download*):
  `C:\Users\PRANA\AppData\Local\Temp\claude\s\687896031996\scratchpad\pg16\pgsql\bin`.
  That scratchpad belongs to the old session; if a new session cannot reach
  it, ask the user before downloading `postgresql-16.16-1-windows-x64-binaries.zip`
  again (SHA-256 `5c0d06f3d26a929ecb36dd931409f1e51a4181355794a259b90aae8bffc57a9f`).
- **Throwaway server recipe** (the script itself was deleted; recreate it in
  the new scratchpad, never in the repo):
  1. Generate 5 passwords with `python -c "import secrets;print(secrets.token_urlsafe(24))"`
     (bootstrap admin, migrator, api role, deletion worker, deletion operator).
  2. `initdb -D <scratch>/pgdata -U fde_bootstrap_admin -A scram-sha-256 --pwfile=<file>`
     (delete the pwfile right after).
  3. `pg_ctl -D <scratch>/pgdata -o "-p 55432 -h 127.0.0.1" -l <scratch>/postgres.log start`.
     Run it as a **background** command: the postgres child keeps the pipe
     open and blocks a foreground call.
  4. `CREATE DATABASE fde`, then run `bash infra/postgres/init-roles.sh` with
     `PGHOST=127.0.0.1 PGPORT=55432 PGPASSWORD=<admin> POSTGRES_USER=fde_bootstrap_admin
     POSTGRES_DB=fde FDE_MIGRATOR_PASSWORD FDE_API_ROLE_PASSWORD
     FDE_DELETION_WORKER_PASSWORD FDE_DELETION_OPERATOR_PASSWORD`.
  5. Write a scratch env file (sourced before each gate; there is **no** repo
     `.env`) exporting: `APP_ENV=test`, `CORS_ALLOWED_ORIGINS=http://localhost:5173`,
     `SUPABASE_URL=https://fde-ci.supabase.invalid`, `DATABASE_URL`
     (fde_api_role), `DIRECT_DATABASE_URL` (fde_migrator),
     `WORKER_DATABASE_URL`, `OPERATOR_DATABASE_URL`, `TEST_ADMIN_DATABASE_URL`
     (bootstrap admin, tests only), all `postgresql+psycopg://…@127.0.0.1:55432/fde`,
     and **`PATH=<pg16 bin>:$PATH`** (the bootstrap drift test needs `psql`).
  6. Cleanup at the end: `pg_ctl -D … stop -m fast`; confirm ports 55432,
     8000, 54399, 5173 are free and no `postgres.exe` runs; scan repo + logs for
     the generated passwords (expect 0 hits); delete pgdata, env file and keys;
     keep `pg16`.
- **Live smoke pattern** used in M2/M3: uvicorn on 127.0.0.1:8000
  (`uvicorn app.main:create_app --factory`), a loopback JWKS server on
  127.0.0.1:54399 serving an ephemeral ES256 key, `SUPABASE_URL=http://127.0.0.1:54399`,
  then exercise the endpoints with two users and assert 0 token fragments in
  the uvicorn log.
- Take a copy of the repo (excluding `node_modules`, `.venv`, `dist`, caches)
  into the scratchpad **before** changing anything, so `diff -ruN baseline .`
  produces the milestone diff.

## 5. Pitfalls already hit (avoid repeating)

- **Python file writes on Windows**: `Path.write_text` defaults to **cp1252**
  and **CRLF**. A non-ASCII character made a write fail *after* truncating the
  file (DATA_MODEL.md was emptied once). Always set `PYTHONUTF8=1` and write
  with `newline="\n"`, or edit with the Edit/Write tools or `sed`. The repo is
  **LF** (`.gitattributes`: `* text=auto eol=lf`). Check with `file <path>`
  (it prints "with CRLF line terminators"); `grep -c $'\r$'` is unreliable in Git Bash.
- **Alembic `version_num` is `varchar(32)`**; long revision ids overflow.
  0003 widens it to `varchar(64)` (conditionally) and keeps it on downgrade.
  Revision ids of 33–64 chars are fine from now on.
- **pytest runs with warnings as errors.** SQLAlchemy 2.1 deprecations become
  500s (`.distinct(col)` → use `.ext(postgresql.distinct_on(col))`), and
  leaked psycopg connections surface as `ResourceWarning` errors in a *later*
  test's setup (share one `TestClient` across threads).
- An integration test that keeps a transaction open on `app.alembic_version`
  deadlocks a later Alembic `ALTER`; roll back between steps.
- `UPDATE … RETURNING` through the ORM needs `populate_existing` or it returns
  stale rows.
- Frontend: ESLint `react-refresh/only-export-components` → put constants in
  `src/lib/*.ts`, not component files. `@typescript-eslint/no-base-to-string`
  rejects `String(init.body)`; tests use `sentJson()` from `src/test/fixtures.ts`.
  Prettier is **not** a project dependency; do not run it.
- END_OF_DAY for *today* is in the future until local midnight, so tests use
  yesterday.

## 6. Architecture facts established so far

- **Roles** (from `init-roles.sh`): `fde_migrator` (Alembic owner),
  `fde_api_role` (runtime, NOINHERIT, member of `fde_rls_user` WITH INHERIT
  FALSE, SET TRUE), `fde_deletion_worker`, `fde_deletion_operator` (NOINHERIT),
  NOLOGIN `fde_rls_user`, `fde_deletion_executor`, `fde_integrity_validator`,
  plus `anon`/`authenticated` (revoked).
- **Per request**: one transaction; `SET LOCAL ROLE fde_rls_user` and
  `set_config('app.current_user_id', uid, true)` before any query
  (`app/db/rls.py`, `app/api/deps.py`). Route dependencies: `CurrentUser`,
  `RlsSession`, `ActiveProfile` (403 `ACCOUNT_DELETION_IN_PROGRESS` lockout).
- **Policy predicate** on every table:
  `user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid`.
- **Tenant-safe keys**: every table has `UNIQUE (user_id, id)`; child tables use
  composite FKs (for example `balance_snapshots (user_id, account_id) →
  accounts (user_id, id)`). Snapshots also have `UNIQUE (user_id, account_id, id)`
  as the target for Milestone 4 account-aware FKs.
- **Privileges**: no application role has `DELETE` on anything. Snapshots are
  `SELECT, INSERT` only (immutable).
- **Money**: `numeric(14,2)` in the DB; two-decimal **strings** in the API
  (`app/api/v1/schemas/money.py`: `InrAmount`, `NonNegativeInrAmount`,
  `format_inr`); JSON floats rejected. Frontend `formatINR` formats the string
  exactly.
- **Timestamps**: API renders all timestamps in UTC `Z`
  (`app/api/v1/schemas/common.py::UtcDateTime`).
- **Errors**: standard envelope `{error:{code,message,details,request_id}}`.
  Cross-user/unknown/malformed ids → **404, never 403**.
- **Snapshots** (ADR-0001/0005): `cutoff_rank` START=1, AS_OF=2, END=3;
  `normalized_effective_at` = local midnight / exact instant / next local
  midnight − 1 µs. Future guard: > now + 5 s → 422 `SNAPSHOT_BOUNDARY_IN_FUTURE`
  (service check + DB trigger SQLSTATE `FDE01`). Anchor = latest with
  `normalized_effective_at <= as_of` ordered by
  (`normalized_effective_at`, `cutoff_rank`, `created_at`, `id`) DESC.
  Freshness: < 7 d FRESH, 7–30 d WARNING, ≥ 30 d CRITICAL, none MISSING.
  Logic lives in `app/services/snapshots.py` (`normalize_boundary`,
  `resolve_anchor`, `classify_freshness`) and is reusable for later milestones.
- **Categories**: 14 India-relevant starters (10 EXPENSE, 4 INCOME) seeded on
  the first `GET /api/v1/categories` while the user has no `is_system` rows.

Full details: `docs/DATA_MODEL.md`, `docs/API_CONTRACTS.md`,
`docs/SECURITY_PRIVACY.md`, `docs/TEST_STRATEGY.md`, `docs/PROJECT_STATUS.md`,
`docs/decisions/ADR-0001..0010.md`.

## 7. Open items carried forward

1. First CI run once the repository is pushed (record it in PROJECT_STATUS).
2. Map `init-roles.sh` onto ADR-0007's "6-phase PG 16 provisioning" against the frozen text.
3. Add the two frozen architecture files to `docs/architecture/` verbatim, then re-check docs and ADRs.
4. Exercise browser sign-in/sign-up/sign-out and the M3 UI against a real Supabase project.
5. Milestone 11: how the deletion pipeline sets `deletion_requested_at` under
   FORCE RLS, and how it removes accounts, categories and snapshots (no role has `DELETE`).
6. Confirm the M3 deviations against frozen v1.3 (especially the
   `version_num` widening and the starter category list). The 13 deviations
   are listed in `docs/PROJECT_STATUS.md` → "Deviations and decisions (Milestone 3)".

## 8. Suggested first message in the new chat

> Read `CHAT_HANDOFF.md` and `docs/PROJECT_STATUS.md` in
> `P:\Claude.env\Financial Decision Engine`, then wait for my Milestone 4 brief.
