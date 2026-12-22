# Project Status

_Last updated: 2026-12-23 (Milestones 1–12 complete, deployed, and restyled after Milestone 12)_

## Current state

- **Code:** all twelve milestones are committed on `main`. The migration head is
  `0009_account_deletion_requests`: 18 application tables, 39 RLS policies.
- **Tests:** 1,585 backend tests (816 unit, 715 integration, 54 acceptance) and 439 frontend tests. See
  [TEST_STRATEGY.md](TEST_STRATEGY.md).
- **CI:** GitHub Actions has passed on every milestone commit and on each later code change. The latest code
  change is `3ed5a10` ([run](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/51030639514)).
- **Hosting:** live at <https://financial-decision-engine-tau.vercel.app> on free tiers (Vercel, Render,
  Supabase). The public checks made on 2026-12-23 are in [DEPLOYMENT.md](DEPLOYMENT.md).
- **Not running:** the account-deletion worker, so a deletion request locks the account and then waits.
- **Signed-in use:** the project owner confirmed it by hand on the live Vercel site, through Supabase Auth
  (reported 2026-12-23). No automated test covers it.
- **Not verified:** the worker has never run against the real Supabase Auth admin API.

### Changes after Milestone 12

| Commit | Change |
|--------|--------|
| `ae148bf` | Render and Vercel manifests; `init-roles.sh` and `run-migrations.sh` support Supabase's non-superuser `postgres` role |
| `296c955` | Tab bar overflow fixed; the API starts without dev dependencies |
| `20a1393` | Redesign: grouped sidebar, gauges and rings, quick-add expense drawer, skeleton loaders |
| `3ed5a10` | Light theme by default with a saved dark option; Inter font |
| `3fb57a3`, `392c97c` | README and documentation updates |

## Milestones

"CI" links the GitHub Actions run for the milestone's own commit: lint, types, migrations, every test that
existed then, and the frontend build.

| Milestone | Status | Commit | CI |
|-----------|--------|--------|----|
| M0: Architecture v1.3 + Final v1.3.1 Audit Addendum, ADR-0001 to 0010 | **Frozen** 2026-12-13 | – | – |
| M1: Repository foundation | **Complete** | `cbada32` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/49155682525) |
| M2: Authentication, ownership & PostgreSQL RLS | **Complete** | `cbada32` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/49155682525) |
| M3: Accounts, categories & balance snapshots | **Complete** | `cbada32` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/49155682525) |
| M4: Transactions, voiding, DB-enforced transfers & snapshot decisions | **Complete** | `7c9d20a` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50542920521) |
| M5: Budgets, recurring rules, scheduled occurrences & manual settlement | **Complete** | `700a1bd` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50606671190) |
| M6: Savings goals, planned allocations & CSV import | **Complete** | `03fdf19` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50623048129) |
| M7: Dual cash-flow curves (L/U), Safe-to-Spend & Horizon Cliff | **Complete** | `e3cd283` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50636225726) |
| M8: Purchase Impact Simulator (Cash Now, Delayed Purchase, Hypothetical EMI) & saved scenarios | **Complete** | `dba1ca2` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50646452778) |
| M9: Financial Early Warning Alerts (computed on read) | **Complete** | `2d09058` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50674668779) |
| M10: Idempotency keys (fenced two-transaction protocol) & append-only audit events | **Complete** | `4f023fd` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50807916198) |
| M11: Account deletion pipeline (`app.account_deletion_requests`, state machine, executor-owned routines, worker, operator requeue, UI) | **Complete.** The worker is not running on the current hosting | `dbfb3cc` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50857800681) |
| M12: API hardening (rate limiting, security headers), frontend code-splitting, Overview chart label, deployment runbook, formal acceptance suite AT-01..AT-54 | **Complete.** Now deployed; see above | `7d141aa` | [passed](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50873462564) |

## About the milestone records below

Each section below describes the project **as it was when that milestone was finished**, and is kept as a dated
record. "NOT RUN" in those tables means the check was not made for that milestone on that date. For what is
true today, use the sections above and the [open items](#open-items).

## Milestone 1: what exists

- Monorepo scaffold:
  - `backend/`: FastAPI app factory, config, JSON logging, error envelope,
    request-id middleware, DB session, `/api/v1/health`, empty layer
    packages, Alembic with baseline `0001_baseline_app_schema`.
  - `frontend/`: Vite + React + TS + Tailwind shell, health indicator,
    `apiClient.ts`, `formatters.ts`.
- `infra/postgres/init-roles.sh`, `docker-compose.yml` (`postgres:16.16`),
  `.env.example`, `.gitignore`, `.gitattributes`.
- `.github/workflows/ci.yml` (backend and frontend jobs).
- `docs/` baseline. ADR-0001 to 0010 are aligned with the frozen Milestone 0
  ADR register, as supplied during the Milestone 1 audit. Each ADR records the
  register summary only; the full rationale is in the frozen v1.3 / v1.3.1
  documents, which are not in this repository.

### Audit changes applied (interim audit, 2026-12-13)

1. `GRANT fde_rls_user TO fde_api_role WITH INHERIT FALSE, SET TRUE`.
   Bootstrap verifies it fail-closed. Integration tests cover it:
   `test_api_role_membership_in_rls_user_is_set_only`,
   `test_api_role_does_not_inherit_rls_user_without_set_local_role`, and
   `test_usage_denied[fde_api_role]`.
2. ADR files renumbered to the frozen register. Code and doc references updated.

### Final audit cleanup (two LOW findings, 2026-12-13)

1. **Role-level `NOINHERIT`.** `fde_api_role`, `fde_deletion_worker` and
   `fde_deletion_operator`:
   - are created `NOINHERIT`;
   - are converged back to `NOINHERIT` on every `init-roles.sh` run;
   - are checked fail-closed by bootstrap (`rolinherit` must be `false`).

   `fde_migrator` stays `INHERIT`, and every other attribute is unchanged.
   `GRANT fde_rls_user TO fde_api_role WITH INHERIT FALSE, SET TRUE` is kept.

   New integration tests:
   - `test_runtime_login_roles_are_noinherit`
   - `test_bootstrap_drift.py::test_rerun_converges_inherit_drift_to_noinherit`,
     which alters the three roles and the membership to `INHERIT`, re-runs
     `init-roles.sh`, and asserts the frozen state is restored.

   The existing `test_api_role_does_not_inherit_rls_user_without_set_local_role`
   still proves an explicit `SET LOCAL ROLE fde_rls_user` succeeds.
   `DATA_MODEL.md`, `SECURITY_PRIVACY.md` and `TEST_STRATEGY.md` are updated.
2. **Frozen sources.** `docs/architecture/` was created. Both
   `Financial_Decision_Engine_Architecture_v1.3.md` and
   `Financial_Decision_Engine_Architecture_v1.3.1_Addendum.md` are **ABSENT**:
   they are not in the repository, and no copy exists anywhere under
   `P:\Claude.env`. They were not reconstructed. `docs/architecture/README.md`
   records the gap.

## Milestone 2: what exists

- **Migration `0002_user_profiles_and_rls`** (run as `fde_migrator`):
  `app.user_profiles` (no FK to `auth.users`, per ADR-0007). It has CHECKs
  for INR, a non-negative buffer, horizon `1..365` and the income-certainty
  enum. `REVOKE ALL` from `PUBLIC`/`anon`/`authenticated`;
  `GRANT SELECT, INSERT, UPDATE` to `fde_rls_user` only. RLS is
  **enabled and forced**, with the single policy
  `user_profiles_owner_isolation` (`FOR ALL TO fde_rls_user`, the same
  `USING` / `WITH CHECK`). Clean `downgrade()`.
- **Local JWT verification** (`app/core/auth.py`): RS256/ES256 only, against
  the cached Supabase JWKS. TTL `JWKS_CACHE_TTL_SECONDS` (600). One forced
  refresh for an unknown `kid`, coalesced under a lock and rate-limited to
  one per 30 s. Required claims `exp`/`iss`/`aud`/UUID `sub`. 401 envelope;
  only reason codes are logged.
- **Config:** `SUPABASE_URL` (required), `SUPABASE_JWKS_URL`,
  `SUPABASE_JWT_ISSUER`, `SUPABASE_JWT_AUDIENCE` (`authenticated`),
  `JWKS_CACHE_TTL_SECONDS`. Placeholders are in `.env.example`; CI uses
  disposable values.
- **Per-transaction RLS session** (`app/api/deps.py`, `app/db/rls.py`): one
  transaction per authenticated request. `SET LOCAL ROLE fde_rls_user` and
  `set_config('app.current_user_id', uid, true)` run before any query. The
  commit finishes before the response is sent (`Depends(scope="function")`).
- **Deletion lockout:** `get_active_profile` provisions, then returns 403
  `ACCOUNT_DELETION_IN_PROGRESS` when `deletion_requested_at` is set.
  Every authenticated route depends on it. `GET /api/v1/health` is
  unchanged and unauthenticated.
- **`GET`/`PATCH /api/v1/me`:** model, repository, service, schemas, router.
  Idempotent auto-provisioning. Strict `PATCH` validation (`extra="forbid"`,
  decimal-string money with JSON floats rejected, IANA timezone, strict
  integer horizon). `updated_at = now()`. `safety_buffer_inr` is always a
  two-decimal string.
- **Frontend:**
  - `@supabase/supabase-js` 2.120.0 is used for Auth only, behind
    `src/auth/gateway.ts`. ESLint blocks `@supabase/*` imports anywhere else.
  - Sign In / Sign Up / Sign Out with session state (`AuthProvider`).
  - `apiClient.ts` attaches `Authorization: Bearer` and surfaces 401 and 403
    `ACCOUNT_DELETION_IN_PROGRESS`.
  - The Profile & Defaults panel uses `GET`/`PATCH /api/v1/me`. The health
    indicator is kept.

### Deviations and findings (Milestone 2)

1. **Deletion-lockout test setup uses the test-only bootstrap superuser,
   not `fde_migrator`.** `FORCE ROW LEVEL SECURITY` applies to the table owner
   and no policy targets `fde_migrator`, so the migrator sees 0 rows and
   updates 0 rows. `test_owner_migrator_is_subject_to_forced_rls` proves this.
   Adding a migrator policy or disabling `FORCE` would weaken the frozen design,
   so it was not done. The Milestone 11 deletion pipeline must define its own
   path for setting `deletion_requested_at` (for example a SECURITY DEFINER
   routine, per ADR-0009).
2. **Bug found and fixed:** the JWKS cache first rate-limited the forced
   refresh against *any* fetch, so a key rotated right after a TTL fetch could
   not be picked up for 30 s. Now only forced refreshes are rate-limited, with a
   separate back-off after failed fetches.
3. **Bug found and fixed:** `PATCH /api/v1/me` returned the pre-update row
   (stale ORM identity map with `UPDATE ... RETURNING`). Fixed with
   `populate_existing`, and covered by `test_patch_persists_exact_decimal_strings`.
4. Added error code `503 AUTH_UNAVAILABLE` for when no JWKS signing keys can
   be obtained. It is not in the brief; the alternative would have been a
   misleading 401.
5. `PATCH` rejects an empty body and explicit `null` for non-nullable fields
   (422). `display_name: null` clears the name.
6. `init-roles.sh` is unchanged in Milestone 2.

## Milestone 12: what exists

- **Rate limiting** (`backend/app/core/rate_limit.py`, in-process, no Redis): sliding-window log keyed by the
  **verified** token subject, else the client address; tiers `general` 300, `write_heavy` 20 (CSV preview and
  commit, simulator evaluate and save), `deletion` 3 per 60 s, all configurable (`RATE_LIMIT_*`); `429`
  `RATE_LIMITED` envelope with an integer `Retry-After` >= 1; `reset()` hook; off in the test settings.
- **Security headers** (`SecurityHeadersMiddleware`): `nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer` on every response, `Cache-Control: no-store` under `/api/v1`.
- **Frontend:** `React.lazy` + `Suspense` for all thirteen tabs, Rolldown vendor chunks, Overview chart label fix.
- **Acceptance suite** AT-01..AT-54, `docs/DEPLOYMENT.md`, `.env.example` completed (rate limits, worker tuning).
- No migration; head stays `0009_account_deletion_requests`.

### Milestone 12 verification (2026-12-21, PostgreSQL 16.16)

| Check | Result |
|-------|--------|
| `uv run ruff check .` / `ruff format --check .` / `mypy` | **PASS** / **PASS** (194 files) / **PASS** (194 files) |
| `uv run pytest -v` (run once, real PG 16.16) | **PASS: 1585 passed in 750.47 s** (1507 + 24 unit tests in `test_m12_hardening.py` + 54 acceptance tests) |
| `AT-01` to `AT-54` | **54 / 54 PASS** (see caveat above) |
| `npm run lint` / `typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS: 398 tests in 38 files** (397 + the lazy-fallback test) |
| `npm run build` | **PASS**, no chunk-size warning: `index` 41.02 kB, `vendor-react` 218.22 kB, `vendor-supabase` 218.88 kB, `LineChart` 432.86 kB |
| `npm audit --omit=dev` | **0 vulnerabilities** |
| `pip-audit` | **NOT RUN** (not installed; nothing downloaded) |
| GitHub Actions, real Supabase sign-in, hosted deployment | **NOT RUN** on 2026-12-21. Since then, GitHub Actions passed on `7d141aa` ([run](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50873462564)) the app was deployed, and the project owner confirmed signed-in use on the live site (reported 2026-12-23) |

## Milestone 11: what exists

- **Migration wrapper** `infra/postgres/run-migrations.sh`: the v1.3.1
  temporary-membership pattern now covers `fde_deletion_executor` as well as
  `fde_integrity_validator` (`GRANT … TO fde_migrator WITH ADMIN FALSE,
  INHERIT FALSE, SET TRUE` before, `EXIT`-trapped `REVOKE … GRANTED BY` after,
  fail-closed verification of zero memberships, no `CREATE` on `app`, and the
  owner, `SECURITY DEFINER`, `search_path` and exact `EXECUTE` grantee of each
  deletion routine), on success and on failure.
- **Migration `0009_account_deletion_requests`** (revises `0008`):
  `app.account_deletion_requests` (table 18 of 18; `user_id` deliberately
  without FK so the `COMPLETED` row survives the purge), the partial unique
  index (one active request per user), the `BEFORE UPDATE` state-machine
  trigger (`FDE04`), `app.sanitize_deletion_error`, and the four
  `fde_deletion_executor`-owned `SECURITY DEFINER` routines:
  `claim_deletion_job`, `record_auth_deletion_result`, `execute_user_purge`
  (EXECUTE: `fde_deletion_worker` only) and `requeue_failed_deletion`
  (EXECUTE: `fde_deletion_operator` only). `fde_rls_user` has `SELECT,
  INSERT` only; the executor reaches the 17 user tables through owner-scoped
  `SELECT, DELETE` policies (no `BYPASSRLS`). Head: 39 policies. See
  [DATA_MODEL.md](DATA_MODEL.md#milestone-11-table-revision-0009_account_deletion_requests).
- **API:** `POST /api/v1/me/deletion` (202, `{"confirm_phrase": "DELETE"}`,
  409 `DELETION_ALREADY_REQUESTED`) and `GET /api/v1/me/deletion` (works while
  locked). `ProfileService.get_active_profile` checks for any deletion request
  before provisioning, so every other route answers 403
  `ACCOUNT_DELETION_IN_PROGRESS` and a purged user is never re-provisioned.
  See [API_CONTRACTS.md](API_CONTRACTS.md#account-deletion-milestone-11).
- **Worker** `backend/app/workers/account_deletion.py`
  (`python -m app.workers.account_deletion [--once]`): `WorkerSettings`
  (`WORKER_DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`; never
  loaded by the API), an injectable `AuthAdminClient` with the urllib-based
  `SupabaseAuthAdminClient`, and `AccountDeletionWorker` (claim → Auth
  delete → record → purge, each in its own short transaction).
- **Frontend:** `requestAccountDeletion` / `fetchDeletionStatus` with
  runtime guards in `apiClient.ts`; `deletionView.ts`; the **Account &
  Privacy** tab (fifth, after Activity; Overview stays first and default)
  with the permanent-deletion warning and a button enabled only once
  `DELETE` is typed exactly; `DeletionStatusCard` (three-step checklist,
  refreshes every 15 s while in flight), also shown under the lockout notice
  on every panel.

### Deviations and decisions (Milestone 11)

1. **No FK on `account_deletion_requests.user_id`** (opaque UUID) so the
   `COMPLETED` record survives the purge and keeps the lockout in force.
2. **Any request, `COMPLETED` included, locks the account**, and the check
   runs before profile provisioning (the brief names the three active
   statuses; locking `COMPLETED` as well stops a still-valid token from
   re-creating an empty profile).
3. **Executor RLS without `BYPASSRLS`:** a `USING (true)` policy on the
   request table and owner-scoped policies on the 17 user tables; the purge
   sets `app.current_user_id` to the one user being deleted, which also
   satisfies the deferred transfer validator (`FDE02`).
4. **Step 3 failure handling is inside `execute_user_purge`** (a
   sub-transaction with an exception block): the purge rolls back
   atomically, the row stays `AUTH_DELETED` with `last_error` and an
   exponential `next_attempt_at` (2^min(attempts, 6) minutes).
   `failure_stage = 'DB_PURGE'` is allowed but never written.
5. **`FAILED` rows accept no same-status update**; only the operator requeue
   changes them.
6. **Routine errors use SQLSTATE `FDE05`** with fixed messages; the
   insert policy only admits a fresh `PENDING_AUTH_DELETION` row; extra
   `CHECK`s tie timestamps to the status.
7. **No final audit event:** `audit_events` are user-owned and purged; the
   `COMPLETED` request row is the non-personal record of the deletion.
8. **`fde_integrity_validator` gets no grant** on the request table (not
   needed).
9. **Error summaries:** the worker strips control characters (PostgreSQL
   text cannot carry NUL) and keeps 200 characters; the routine redacts
   token-like content again. Only a short `error_code` from a Supabase error
   body is ever passed on.
10. **Earlier schema tests** (M2–M10) asserted that `fde_deletion_executor`
    had no privileges and that each table had only its owner policy; they
    now leave out the executor, whose exact grants and policies are asserted
    in `test_m11_schema_rls.py`.

### Milestone 11 verification (2026-12-21, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256` on every `pg_hba.conf` line) and newly generated passwords,
using the PostgreSQL 16.16 binaries kept from Milestone 4 (no new download).
`init-roles.sh` (unchanged) completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| Server version (startup log) | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `run-migrations.sh upgrade head` (0008 → 0009) | **PASS**: post-migration "verified (no lingering membership, no CREATE on app, routine owners and EXECUTE grants)". Catalog: version `0009_account_deletion_requests`, 39 policies, 19 tables in `app` (18 application tables + `alembic_version`), 4 executor-owned routines, 0 memberships |
| `run-migrations.sh downgrade 0008_idempotency_and_audit_events` | **PASS**: 19 policies, 18 tables, 0 executor routines, 0 memberships |
| `run-migrations.sh upgrade head` again | **PASS**: 39 policies, 19 tables, 4 executor routines, 0 memberships |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 188 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 188 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16, run once) | **PASS**: **1507 passed** in 1131.49 s (1413 before Milestone 11, so +94: 102 new tests (`test_m11_account_deletion` 21, `test_m11_schema_rls` 57, `test_m11_deletion_api_worker` 24) minus **8 removed**, verified by comparing the test ids of the M10 and M11 runs: the `fde_deletion_executor` cases of `test_other_roles_have_no_table_privileges` (M3, M4, M5, M6, M8), `test_other_roles_have_no_effective_table_privilege` (M2 `test_user_profiles_rls`) and `test_no_privileges_for_other_roles` (M10, two tables). The executor has `SELECT, DELETE` since `0009`, so "no privileges" no longer holds; `test_m11_schema_rls.py` asserts its exact grants and policies instead. No other id was lost or added outside the M11 files; `test_alembic` was edited but keeps its single test) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 397 tests in 38 files (367 in 35 before; new: `deletionApi`, `deletionView`, `AccountPanel`, `App`) |
| `npm run build` | **PASS** (main chunk 1,060.92 kB, gzip 294.50 kB, over Vite's 500 kB advisory limit; not an error) |
| Deletion worker against a real Supabase Auth admin API | **NOT RUN** (tests use a fake Auth client and a stubbed `urlopen`) |
| Account & Privacy tab in a real browser / live API smoke | **NOT RUN** (component tests and TestClient + PG 16.16 only) |
| Password scan | The 5 generated passwords: **0** hits in the repository, the saved diff (with untracked files) and the kept logs; control check matched |
| Cleanup | Server stopped (`pg_ctl stop -m fast`: "server stopped"); 0 listeners on 55432; 0 `postgres` processes. Data directory, `env.sh` and the patterns file deleted. PG 16.16 binaries **kept** outside the repository |

Fixes made during implementation and verification:

- `last_error` handling: a NUL byte in an Auth error summary could not be sent
  to PostgreSQL, so the failure was never recorded; the worker now strips
  control characters first.
- Earlier schema tests (M2–M10) were scoped to exclude the executor's new
  grants and policies.
- Files written on Windows were normalized from CRLF to LF.

## Milestone 10: what exists

- **Migration `0008_idempotency_and_audit_events`** (revises
  `0007_purchase_scenarios`): `app.idempotency_keys` and `app.audit_events`
  (application tables 16 and 17 of 18, owned by `fde_migrator`, ENABLE +
  FORCE RLS, one fail-closed owner policy each; head has 19 policies).
  `fde_rls_user` has `SELECT, INSERT, UPDATE` (never `DELETE`) on idempotency
  keys and `SELECT, INSERT` only on audit events, which are append-only. The
  `BEFORE UPDATE` guard `app.trg_guard_idempotency_key_update()` (owner
  `fde_migrator`, `SET search_path = ''`) raises `FDE03` for any change to an
  unexpired `COMPLETED` row and for a completion with another claim token.
  See [DATA_MODEL.md](DATA_MODEL.md#milestone-10-tables-revision-0008_idempotency_and_audit_events).
  `test_alembic.py` and `.github/workflows/ci.yml` expect the new head and
  add a `0008 → 0007 → head` round trip.
- **Fenced two-transaction idempotency** (ADR-0009):
  `repositories/idempotency_keys.py`, `services/idempotency.py` (key
  validation, the canonical request hash, T1 claim with `INSERT … ON
  CONFLICT DO NOTHING` then `SELECT … FOR UPDATE NOWAIT`, replay, 409/422
  decisions, stale and expired re-claims, the fenced T2 completion, the
  best-effort lease release) and `api/idempotency.py` (the `Idempotency`
  dependency that replaces `ActiveProfile` on the nine wired routes, and
  `respond(...)`, which returns the stored JSON with
  `Idempotency-Replayed: true` on a replay). Without the header the routes
  behave exactly as before. CORS now allows `Idempotency-Key` and exposes
  `Idempotency-Replayed`. See
  [API_CONTRACTS.md](API_CONTRACTS.md#idempotency-keys-milestone-10).
- **Audit events:** `services/audit.py` (`AuditService.record`, a fixed
  catalogue of 14 event types with their entity type and allowed metadata
  keys, strict sanitizing: ids, two-decimal amounts, ISO dates, counts,
  booleans and short codes only), `repositories/audit_events.py`, and a
  `record` call inside the same transaction as each of the 14 actions.
  **`GET /api/v1/audit-events`** (`endpoints/audit_events.py`,
  `schemas/audit.py`) lists a user's events newest first with
  `event_type` / `entity_type` filters and `limit` / `offset` paging.
- **Frontend:**
  - `apiClient.ts`: `idempotencyKey` on `apiRequest`; `WriteOptions` and
    `idempotencyKeyFor` (a fresh `crypto.randomUUID()` per call unless the
    caller passes a key to retry with) on `createTransaction`,
    `voidTransaction`, `createTransfer`, `voidTransfer`, `recordSnapshot`,
    `commitCsvImport`, `settleWithTransaction`, `settleManually` and
    `createScenario`; friendly messages for the four idempotency codes;
    `fetchAuditEvents` with runtime guards for every field (metadata values
    must be strings, integers, booleans or `null`). No new npm package.
  - **Activity** tab, fourth after Overview, Simulator and Alerts
    (`ActivityPanel.tsx`, `activityView.ts`): newest events first with a
    readable label, the local time (UTC in the line below and in the
    tooltip), a "safe retry" mark for keyed requests and the metadata as
    labelled facts (amounts in INR, calendar dates, short ids, a status
    change as "Pending → Settled"); an event filter; Newer / Older paging of
    25; Refresh; the empty state; inline errors and the lockout notice.

### Deviations and decisions (Milestone 10)

1. **Profile provisioning before the claim.** With a key, the profile is
   provisioned and the deletion lockout checked in a short transaction of
   its own that commits before T1, because the claim row references the
   profile and a first-ever request would otherwise claim against an
   uncommitted profile. Without a key, provisioning stays in the request's
   transaction as before. Order of checks: 401, 403, 422
   `INVALID_IDEMPOTENCY_KEY`, 422 `VALIDATION_ERROR` (FastAPI validates the
   body before the route runs, so an invalid body never creates a claim).
2. **Request hash:** SHA-256 of the canonical JSON of `{method,
   route_template, path_params, body}` where `body` is the *validated*
   request body (`model_dump(mode="json")`) and UUID path parameters are
   canonical. Two requests that validate to the same values (key order,
   `"250.0"` vs `"250.00"`, an upper-case UUID in the path) are the same
   request.
3. **`route_template` is the full template** including `/api/v1`, derived
   from the matched route (FastAPI keeps an including router's prefix out of
   `route.path`).
4. **Errors are never stored.** A business failure (any 4xx or 5xx raised by
   the action) rolls back T2 and releases the lease at once; a retry with the
   same key, corrected or not, re-claims it. Only success responses are
   replayed.
5. **Commit-time failure after completion:** if T2's `COMMIT` itself fails
   (for example the deferred transfer validator, 500
   `TRANSFER_INTEGRITY_VIOLATION`) after the completion update, nothing is
   stored and the lease is not released; it expires after 60 seconds.
6. **`request_id` truncation:** `audit_events.request_id` is `varchar(64)`
   as specified, while `X-Request-ID` may be up to 128 characters
   (Milestone 1); the event keeps the first 64.
7. **Audit events are written for every request**, keyed or not;
   `idempotency_key` records the key when there was one. A replay writes no
   second event. `savings_goal.archived` is written only for a `PATCH` that
   archives an active goal, and `purchase_scenario.archived` only when the
   scenario was not archived already (archiving is idempotent).
   `occurrence.skipped` is audited but its route is not in the brief's
   idempotency list and takes no key.
8. **Lease and retention** are fixed at 60 seconds and 24 hours, computed by
   the database clock (`now()`), not the service clock.
9. **Frontend keys:** each call sends a new random key, so two deliberate
   submissions stay two writes; a caller that retries the same write passes
   the same `idempotencyKey`. No screen retries automatically yet.

### Milestone 10 verification (2026-12-21, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256` on every `pg_hba.conf` line) and newly generated passwords,
using the PostgreSQL 16.16 binaries kept from Milestone 4 (no new download).
`init-roles.sh` (unchanged) completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| Server version (startup log) | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → … → 0007 → 0008_idempotency_and_audit_events`; post-migration "verified (no lingering membership, no CREATE on app)". Catalog: version `0008_idempotency_and_audit_events`, 19 policies, 18 tables in `app` (17 application tables + `alembic_version`), the guard function present, 0 validator memberships |
| `run-migrations.sh downgrade 0007_purchase_scenarios` | **PASS**: version `0007_purchase_scenarios`, 17 policies, 16 tables, no guard function, 0 memberships |
| `run-migrations.sh upgrade head` again | **PASS**: version `0008_idempotency_and_audit_events`, 19 policies, 18 tables, 1 guard function, 0 memberships |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 177 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 177 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16, nothing else running, run once) | **PASS**: **1413 passed** in 589.46 s (1282 before Milestone 10; 131 new: `test_m10_idempotency_audit` 28, `test_cors` 2, `test_m10_schema_rls` 65, `test_m10_idempotency_audit_api` 36; `test_alembic` updated for the new head and the `0008 → 0007 → head` round trip) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` (nothing else running) | **PASS**: 367 tests in 35 files (319 in 32 before Milestone 10; 48 new: `auditApi` 35, `activityView` 6, `ActivityPanel` 6, `App` 1) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 1,052.94 kB, gzip 292.61 kB, over its 500 kB advisory limit; it was 1,043.85 kB at Milestone 9; not an error) |
| Activity tab in a real browser | **NOT RUN** for M10 (covered by component tests with a fake auth gateway) |
| Live API smoke over HTTP | **NOT RUN** for M10 (the 36 API tests drive the real app and PG 16.16 through TestClient, including real `FOR UPDATE NOWAIT` contention from a second connection) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials) |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff (with every untracked file) and the kept logs; the control check against the credentials file matched |
| Cleanup | Server stopped (`pg_ctl stop -m fast`: "server stopped"); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Fixes made during implementation and verification:

- A re-claimed key wrote `response_body` as the JSON value `null` instead
  of SQL NULL, which `ck_idempotency_keys_status_response` refused (500 on
  re-claim). The ORM column is now `JSONB(none_as_null=True)`.
- `route_template` came out as `/transactions` because FastAPI keeps the
  `/api/v1` prefix out of `route.path`; the template is now derived from the
  matched route and the request path (`/api/v1/transactions`).
- The browser could not have sent `Idempotency-Key` cross-origin: CORS now
  allows it and exposes `Idempotency-Replayed` (two new CORS unit tests).
- The Activity panel set its loading state synchronously inside an effect
  (ESLint `react-hooks/set-state-in-effect`); it is now set in the event
  handlers that start a load.

## Milestone 9: what exists

- **No migration.** Head stays `0007_purchase_scenarios` (15 of 18
  application tables, 17 RLS policies). Alerts are **computed on every read
  and never stored**: no alert table, no dismissals, no AI text, and reading
  them writes nothing (row count and checksum of every application table
  unchanged, proven by
  `test_m9_alerts_api.py::test_reading_alerts_writes_nothing`).
- **Pure engine** `backend/app/domain/alerts.py` (no I/O, no clock, no AI,
  `Decimal` only; rules in
  [FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-9-financial-early-warning-alerts)):
  `evaluate_alerts(projection, sts, inputs, extra)` returns an `AlertsReport`
  (summary counts and ordered alerts) from the Milestone 7 projection and
  Safe-to-Spend. Ten categories: `SHORTFALL`, `BUFFER_BREACH`,
  `HORIZON_CLIFF`, `ACCOUNT_SHORTFALL`, `SAME_DAY_COLLISION`,
  `STALE_SNAPSHOT`, `OVERDUE_BILL`, `OVERDUE_INCOME`,
  `POTENTIAL_DOUBLE_COUNT` (untimed same-day transactions, and pending
  occurrences that a recorded transaction already matches with the
  Milestone 5 scorer) and `BUDGET_PACE`. Every alert has a fixed-template
  title, explanation and next step in the app, and typed evidence holding
  every figure the text quotes.
- **Backend:** `repositories/alert_inputs.py` (budgets of the month of `d0`
  with category names; one ledger query for budget spend and the duplicate
  check; the transactions already linked to an occurrence; the categories of
  pending occurrences; all filtered on `user_id` inside RLS),
  `services/alerts.py` (the baseline loaded exactly as for `GET /sts`, with
  the profile's buffer), `schemas/alerts.py` and **`GET /api/v1/alerts`**
  (`endpoints/alerts.py`, included in `router.py`) with `CurrentUser` +
  `RlsSession` + `ActiveProfile`. See
  [API_CONTRACTS.md](API_CONTRACTS.md#financial-early-warning-alerts-milestone-9).
- **Frontend:**
  - `fetchAlerts` with shape guards for every field, including each
    evidence kind. No new npm package.
  - **Alerts** tab, third after Overview and Simulator: horizon presets
    7d–365d; Confirmed only / Include estimated with the estimated-income
    caution; severity chips with the unfiltered counts; category chips for
    the categories that have alerts; cards with a severity badge (icon,
    word and colour), category, date, title, explanation, the evidence as
    label/value pairs, the next step, and ids under "Reference ids"; an
    empty state when there is nothing to flag and another when a filter
    matches nothing.
  - The tab was also rendered in a real browser (Vite dev server, a real
    `GET /alerts` response captured from the throwaway PG 16.16 database,
    a temporary preview page since deleted) at desktop and phone widths and
    checked by eye.

### Deviations and decisions (Milestone 9)

1. **Budget spend:** the brief says "DEBIT"; the ledger has no such type, so
   `BUDGET_PACE` uses the Milestone 5 rule (non-voided `EXPENSE` minus
   non-voided `REFUND` in the category), counting only transactions dated on
   or before `d0`. It can therefore be lower than the Budgets screen while a
   future-dated expense exists (pinned by an integration test).
2. **"Active monthly budgets"** are the budgets whose month is the month of
   `d0` (budgets have no active flag).
3. **Stale snapshots follow the Milestone 7 freshness bands** (ADR-0005):
   7–29 days → WARNING, 30 days or more → CRITICAL; an account with no
   snapshot → WARNING.
4. **Overdue bills:** 1–30 days late → WARNING, more than 30 → CRITICAL (the
   Milestone 7 "severely overdue" line). Occurrences on archived accounts are
   ignored, as in the projection.
5. **Budget thresholds** compare the percentage rounded half-up to two
   decimals; "ahead of pace" compares `spent × days_in_month` with
   `limit × day_of_month` exactly.
6. **Likely duplicates** use the Milestone 5 scorer with its 31-day
   candidate window, on the same account, among transactions not already
   linked to an occurrence, and report only the best candidate at a score of
   70 or more.
7. **`SHORTFALL` and `BUFFER_BREACH` are mutually exclusive;** a shortfall's
   evidence carries the unencumbered minimum and the buffer instead.
8. **`amount_inr` is never negative:** it is the size of the problem, so a
   larger problem sorts first within its severity and category.
9. **The buffer always comes from the profile:** `safety_buffer_inr` is not
   a parameter of `GET /alerts` and is refused with 422 like any unknown
   parameter.
10. **UI:** filters are sent to the server and the counts always come from
    the unfiltered `summary`; category chips appear only for categories with
    alerts (plus the selected one, so it can be cleared).

### Milestone 9 verification (2026-12-21, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256` on every `pg_hba.conf` line) and newly generated passwords,
using the PostgreSQL 16.16 binaries kept from Milestone 4 (no new download).
`init-roles.sh` (unchanged) completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| Server version (startup log) | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004 → 0005 → 0006 → 0007_purchase_scenarios`; post-migration "verified (no lingering membership, no CREATE on app)". Catalog: version `0007_purchase_scenarios`, 17 policies, 16 tables in `app` (no Milestone 9 migration) |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 164 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 164 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16, nothing else running) | **PASS**: **1282 passed** in 1521.84 s (1154 before Milestone 9; 128 new: `test_alerts` 95, `test_m9_alerts_api` 33) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` (nothing else running) | **PASS**: 319 tests in 32 files (268 in 29 before Milestone 9; 51 new: `alertsApi` 25, `alertsView` 18, `AlertsPanel` 7, `App` 1) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 1,043.85 kB, gzip 289.92 kB, over its 500 kB advisory limit; it was 1,030.52 kB at Milestone 8; not an error) |
| Alerts tab in a real browser | Checked by eye on the Vite dev server with a real `GET /alerts` response (13 alerts in 8 categories: 5 CRITICAL, 7 WARNING, 1 INFO) at desktop width and at 375 px (no horizontal overflow; a category filter narrowed the list to 2 of 13 with the counts unchanged); no display fixes were needed; the temporary preview page was deleted afterwards |
| Live API smoke over HTTP | **NOT RUN** for M9 (the 33 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff (with every untracked file) and the kept logs; the control check against the credentials file matched |
| Cleanup | Server stopped (`pg_ctl stop -m fast`: "server stopped"); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Fixes made during implementation and verification:

- A ledger query used SQLAlchemy's `Result.tuples()`, deprecated in 2.1;
  with warnings treated as errors the alerts route returned 500 in the
  integration tests. It now uses `.all()`.
- A unit-test fixture recorded its balance 13 days before `d0`, which added
  an unintended stale-snapshot alert; it now records it on `d0`.
- Two integration seeds reused an account name, which the active-name
  unique index refuses; the accounts were renamed.

## Milestone 8: what exists

- **Migration `0007_purchase_scenarios`** (through `run-migrations.sh`, like
  every revision): `app.purchase_scenarios` (application table 15 of 18)
  stores the inputs of a saved simulation (title, price, target date,
  horizon, income certainty, optional EMI terms, notes, archive flag), never
  its results. Owner `fde_migrator`, `ENABLE` + `FORCE ROW LEVEL SECURITY`,
  one fail-closed owner policy, `SELECT, INSERT, UPDATE` for `fde_rls_user`
  and never `DELETE`; 11 CHECKs and a newest-first index. Head has 17 RLS
  policies. See
  [DATA_MODEL.md](DATA_MODEL.md#milestone-8-table-revision-0007_purchase_scenarios).
- **Pure engine** (no I/O, no clock, no AI, `Decimal` only; rules in
  [FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-8-purchase-impact-simulator-cash-now-delayed-purchase-hypothetical-emi)):
  - `backend/app/domain/emi.py`: `REDUCING_BALANCE`, `FLAT_RATE` and
    `NO_COST_EMI` (subvention) schedules in whole paise, `ROUND_HALF_UP`,
    `(1 + r)^n` as an exact ratio, final-instalment reconciliation, 18% GST
    per instalment on interest only, month-end-clamped due dates and the loan
    totals. The four frozen reference vectors reproduce exactly.
  - `backend/app/domain/simulator.py`: Cash Now, Delayed Purchase and
    Hypothetical EMI overlaid on a copy of the Milestone 7 daily curve, the
    status precedence, and the EMI horizon separation (each instalment
    `HORIZON`, `LOOKAHEAD` or `BEYOND`; only the first two are overlaid).
  - `backend/app/domain/cashflow.py` (a Milestone 7 file): the daily
    recurrence step is now the public `curve_point`, used by `_curve` and by
    the simulator; the projection itself is unchanged (the 50 Milestone 7
    unit tests and 20 API tests pass in the full run).
- **Backend:** `models/purchase_scenario.py`,
  `repositories/purchase_scenarios.py` (also filtered on `user_id`),
  `services/simulator.py` (baseline loaded exactly as for `GET /sts`, profile
  defaults, service clock, the target-date window), `schemas/simulator.py`
  and six routes under **`/api/v1/simulator`** (included in `router.py`)
  with `CurrentUser` + `RlsSession` + `ActiveProfile`. See
  [API_CONTRACTS.md](API_CONTRACTS.md#purchase-impact-simulator-milestone-8).
- **Frontend:**
  - Typed client functions with shape guards for every field:
    `evaluatePurchase`, `listScenarios`, `createScenario`,
    `evaluateScenario`, `archiveScenario`. No new npm package.
  - **Simulator** tab, second after Overview (which stays first and the
    default): the purchase form (price, date, horizon with blank meaning the
    profile default, income certainty with the estimated-income caution,
    optional EMI terms); the Cash now, Delayed purchase and EMI cards side by
    side with status badges; the comparison chart (baseline U and the chosen
    plan's U as step lines, the dashed buffer line, the shaded 7-day
    lookahead, an exact-INR tooltip, a table view of every point); the EMI
    loan cost and amortisation table over the full tenure, apart from the
    EMI's bounded liquidity impact, with a "Beyond horizon" badge on
    instalments outside the window; and Saved scenarios (save, re-evaluate,
    load into the form, archive, show archived).
  - The Simulator was also rendered in a real browser (Vite dev server,
    fixture data, a temporary preview page since deleted) at desktop and
    phone widths and checked by eye.

### Deviations and decisions (Milestone 8)

1. **FK column:** the brief's DDL says `REFERENCES app.user_profiles(id)`;
   the profile key is `user_id` (revision 0002), so the FK references
   `app.user_profiles (user_id)` like every earlier table.
2. **Extra CHECK `ck_purchase_scenarios_cash_only_defaults`** (hardening): a
   scenario without EMI terms keeps the down payment, processing fee and GST
   flag at their defaults.
3. **`notes` is capped at 2,000 characters by the API** (the column is
   `text`); blank notes are stored as NULL and titles are trimmed.
4. **The target date is checked when a scenario is saved** as well as when
   one is evaluated (422 `TARGET_DATE_OUT_OF_RANGE`); a saved scenario whose
   date has passed can be read and archived but not evaluated.
5. **Omitted horizon and certainty are resolved from the profile when a
   scenario is saved** and stored with it, so it keeps evaluating the same
   way after the profile changes; the column defaults are never relied on.
6. **Archiving is idempotent**, and **archived scenarios can still be read
   and evaluated**. There is no edit or delete route.
7. **The safety buffer always comes from the profile** (no request override),
   as in `GET /sts`.
8. **Delayed Purchase is judged on the horizon only:** the earliest day that
   keeps every horizon trough at or above the buffer; any baseline breach
   within the horizon means no safe day. The lookahead shows up through each
   plan's cliff and `CLIFF_WARNING`; it is not used to pick the date.
9. **EMI overlay window:** the upfront amount (down payment + processing
   fee) on the target date, and the instalments due up to the end of the
   7-day lookahead (`d0 + min(h + 7, 372)`); later instalments appear only in
   the loan schedule and totals.
10. **Status precedence** `SHORTFALL` > `BREACHES_BUFFER` > `CLIFF_WARNING` >
    `SAFE`; the baseline's own outcome is reported beside every plan.
11. **Rates are decimal strings** (`"15.5"`, at most 3 places; JSON floats
    refused) and are returned with exactly 3 places (`"15.000"`).
12. **`cashflow.curve_point`:** the Milestone 7 recurrence step was made
    public so the simulator replays exactly the same day logic; behaviour is
    unchanged.
13. **UI:** a blank horizon means the profile default (the request then
    omits `horizon_days`); the chart converts amounts with `Number()` only to
    place points and every label shows the exact decimal string; the only
    money comparison in the browser (down payment below the price) is done
    on whole paise with `BigInt`.

### Milestone 8 verification (2026-12-20, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256` on every `pg_hba.conf` line) and newly generated passwords,
using the PostgreSQL 16.16 binaries kept from Milestone 4 (no new download).
`init-roles.sh` (unchanged) completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| Server version (startup log) | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004 → 0005 → 0006 → 0007_purchase_scenarios`; post-migration "verified (no lingering membership, no CREATE on app)". Catalog: version `0007_purchase_scenarios`, `app.purchase_scenarios` present, 17 policies, 16 tables in `app`, 0 lingering memberships |
| `run-migrations.sh downgrade 0006_savings_goals_and_csv_import` | **PASS** (exit 0): version `0006_savings_goals_and_csv_import`, table gone, 16 policies, 15 tables, 0 lingering memberships |
| `run-migrations.sh upgrade head` again | **PASS** (exit 0): version `0007_purchase_scenarios`, table present, 17 policies, 16 tables, 0 lingering memberships |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 157 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 157 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16, nothing else running) | **PASS**: **1154 passed** in 1064.86 s (1023 before Milestone 8; 131 new: `test_emi_simulator` 41, `test_m8_schema_rls` 41, `test_m8_simulator_api` 49; `test_alembic` is still 3 tests, now covering 0007 → 0006 → head) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` (nothing else running) | **PASS**: 268 tests in 29 files (201 in 25 before Milestone 8; 67 new: `simulatorApi` 23, `simulatorForm` 28, `simulatorView` 5, `SimulatorPanel` 10, `App` 1) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 1,030.52 kB, gzip 286.63 kB, over its 500 kB advisory limit; it was 999.11 kB at Milestone 7; not an error) |
| Simulator in a real browser | Checked by eye on the Vite dev server with fixture data (a breaching Cash Now, a 12-day delay, a 12-month EMI with GST, two saved scenarios) at desktop and phone widths; six display fixes followed (below); the temporary preview page was deleted afterwards |
| Live API smoke over HTTP | **NOT RUN** for M8 (the 49 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff and the kept logs |
| Cleanup | Server stopped (`pg_ctl stop -m fast`: "server stopped"); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Runs stopped or failed during verification (the table above records the
clean runs):

- The first full backend run was started as `uv run pytest -v -p
  no:cacheprovider` while its log header said `uv run pytest -v`. It was
  stopped before it finished and no result was taken from it (0 pytest
  processes and 0 other database sessions were left); the gate was rerun
  with the exact command.
- A targeted run of the new schema tests first failed at collection
  ("function uses no argument 'overrides'"): a `parametrize` decorator had
  landed on the wrong test. It now decorates the cash-only-defaults test.

Fixes made during implementation and verification:

- A Recharts tooltip component created during render failed the
  react-hooks lint; the tooltip is now a render prop.
- From the browser check: the "Lookahead" label sat inside the top of the
  plot, where a line near the top of the range ran through it (it now sits
  above the plot); the legend listed the plan before the baseline (Recharts
  sorts items by name by default; they are now sorted by data key); the
  two-line "beyond horizon" note was squeezed into a pill (now a block
  note); explanations such as "Down payment and processing fee" squeezed
  their labels (now shown under the label); saved scenarios with long
  summaries put their buttons on a new line while short ones did not (now
  consistent); and the chart caption read "the emi plan" (each plan now has
  its own phrase, pinned in two tests).

## Milestone 7: what exists

- **No migration.** Head stays `0006_savings_goals_and_csv_import`; every
  input table already existed.
- **Pure engine** (no I/O, no clock, no AI, `Decimal` only; rules in
  [FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-7-cash-flow-projection-safe-to-spend-and-the-horizon-cliff)):
  - `backend/app/domain/cashflow.py`: per-account anchor and replay to `d0`
    (snapshot boundaries, explicit decisions, ambiguous untimed same-day
    transactions, pending asymmetry, manual settlements), `PENDING`
    occurrences with unlimited overdue rollover and income certainty,
    earmark curve `E_cum`, daily L and U curves with outflows before inflows
    from `d0` to `d0 + min(horizon + 7, 372)`, same-day collisions,
    per-account minimum and shortfall.
  - `backend/app/domain/sts.py`: Safe-to-Spend, binding trough date and
    drivers, the evidence-based Horizon Cliff, and the warnings summary.
  - `backend/app/domain/snapshot_rules.py`: the anchor ordering and freshness
    rules, moved unchanged out of `app.services.snapshots` so the pure engine
    does not import the database layer (`services/accounts.py` and
    `tests/unit/test_snapshot_rules.py` now import them from there).
- **Backend:** `repositories/cashflow_inputs.py` (read-only loads, also
  filtered on `user_id`; rows dated before an account's anchor are not
  loaded unless a decision names them), `services/sts.py` (profile defaults,
  service clock), `schemas/sts.py` and **`GET /api/v1/sts`** with
  `CurrentUser` + `RlsSession` + `ActiveProfile`. See
  [API_CONTRACTS.md](API_CONTRACTS.md#safe-to-spend-milestone-7).
- **Frontend:**
  - `recharts` **3.11.3** and its peer `react-is` **19.3.1** added, both
    pinned exactly (`npm install --save-exact`; 37 packages added, "found 0
    vulnerabilities").
  - Typed `fetchSts` with shape guards for every field.
  - **Overview** is the new first and default tab: hero Safe-to-Spend card
    (buffer, L vs U now, earmarked, tightest day, binding drivers), horizon
    presets 7d–365d and a Confirmed only / Include estimated toggle with a
    caution badge, the Horizon Cliff banner, the dual-curve chart (Recharts
    `ResponsiveContainer` + `LineChart`: L and U troughs as step lines, a
    dashed safety-buffer `ReferenceLine`, the shaded 7-day lookahead, INR
    tooltip) with a table view of every point, a "Things to check" list from
    the warning counts, and the per-account health table (balance,
    freshness badge, lowest projected balance and date, "Account shortfall"
    badge).
  - The chart was also rendered in a real browser (Vite dev server, fixture
    data, a temporary preview page since deleted) and checked by eye.

### Deviations and decisions (Milestone 7)

1. **Horizon Cliff rule:** `triggered = lookahead_min_u < min_unencumbered AND
   projected_u_after_sts < buffer`. With a healthy horizon this equals the
   brief's direct rule; when the horizon already breaches the buffer
   (STS = 0) it fires only for a deeper trough past the horizon. Both
   branches are unit-tested; see FINANCIAL_RULES §6.
2. **`cliff_date` is null when the cliff is not triggered**; the window's
   minimum is still reported as `lookahead_min_unencumbered_inr`.
3. **Response additions:** `earmarked_through_horizon_inr`,
   `min_liquid_balance_date`, `horizon_cliff.lookahead_start_date` /
   `lookahead_end_date` / `lookahead_min_unencumbered_inr`, and per account
   `anchor_snapshot_id`, `snapshot_age_days`, `missing_snapshot`,
   `ambiguous_same_day_txn_ids`.
4. **`total_earmarked_inr` = earmarks dated on or before `d0`**, so
   `current_unencumbered = current_liquid - total_earmarked`.
5. **Transfers are neutral in the aggregate:** future-dated transfer legs
   enter the aggregate curve as each day's net transfer effect; per account
   they are ordinary flows; they are never binding drivers.
6. **`overdue_income_count` counts every overdue `PENDING` income**, whatever
   its certainty and the scenario.
7. **`includes_estimated_income` follows the scenario** (`INCLUDE_ESTIMATED`),
   even when no estimated income falls in the window.
8. **Binding drivers:** at most 5, largest first; overdue expenses carry
   `is_overdue` and the `d0` date they were rolled onto; earmarks keep their
   allocation date.
9. **Unknown query parameters are 422** (`extra="forbid"` on the query
   model), like unknown body fields elsewhere.
10. **A manual settlement dated after `d0`** (only possible after a profile
    timezone change) is projected on `settled_date` instead of `d0`.
11. **Reads are not one snapshot:** the six reads run in the request's
    `READ COMMITTED` transaction, so a write committed between them can mix
    states for one response; the next request is consistent. A
    `REPEATABLE READ` transaction would need the RLS session to start
    differently (open item 16).
12. **Chart:** L and U are drawn as step lines (a day's trough holds until the
    next day) in the validated categorical slots 1 (blue) and 2 (orange);
    the buffer line is neutral grey; amounts are converted with `Number()`
    only to place points, and every label shows the exact decimal string.

### Milestone 7 verification (2026-12-20, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256` on every `pg_hba.conf` line) and newly generated passwords,
using the PostgreSQL 16.16 binaries kept from Milestone 4 (no new download).
`init-roles.sh` (unchanged) completed ("bootstrap complete"). Milestone 7 adds
no migration, so the catalog checks of earlier milestones were not repeated.

| Check | Result |
|-------|--------|
| Server version (startup log) | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004 → 0005 → 0006` (head unchanged: `0006_savings_goals_and_csv_import`); post-migration "verified (no lingering membership, no CREATE on app)" |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 146 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 146 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16, nothing else running) | **PASS**: **1023 passed** in 1846.74 s (953 before Milestone 7; 70 new: `test_cashflow_sts` 50, `test_m7_sts_api` 20) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` (nothing else running) | **PASS**: 201 tests in 25 files (177 in 23 before Milestone 7) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 999.11 kB, gzip 278.44 kB, over its 500 kB advisory limit; it was 548.67 kB before Recharts; not an error) |
| Overview chart in a real browser | Checked by eye on the Vite dev server with fixture data (30-day horizon, triggered cliff, account shortfall); the temporary preview page was deleted afterwards |
| Live API smoke over HTTP | **NOT RUN** for M7 (the 20 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff and the kept logs |
| Cleanup | Server stopped (`pg_ctl stop -m fast`: "server stopped"); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Runs that failed during verification (both were overlapping runs; the table
above records the clean reruns):

- The first full backend run overlapped the frontend gates: **1 failed, 1022
  passed** in 1783.21 s.
  `test_accounts_api.py::test_snapshot_within_the_tolerance_is_not_yet_the_anchor`
  failed on its first line: `POST /accounts` returned **503
  `DATABASE_UNAVAILABLE`** after 2,923 ms (the connect and pool timeouts are
  3 s), before any snapshot or anchor code ran. It is not a regression from
  the `snapshot_rules` extraction: the moved code is identical to `HEAD`
  (only one docstring was shortened), and the test passed alone (1 passed in
  5.79 s) and in the full run above.
- The first frontend run overlapped the backend suite: `npm test` exited 1
  with 16 "Failed to start forks worker … Timeout waiting for worker to
  respond" errors. The 9 files that started passed (75 tests); 16 never
  started. The run above is clean.
- Even alone, the backend suite took 1846.74 s, against 406.77 s for 953
  tests at Milestone 6. The new tests do not explain it (19 of the 20 API
  tests took 79.82 s on their own); the cause was not investigated (open
  item 19).

Fixes made during implementation and verification:

- `Result.tuples()` emits a SQLAlchemy deprecation warning, which the test
  settings turn into an error (a 500 in the API test); the repository now
  iterates the result directly.
- `ZoneInfoNotFoundError` is a `KeyError`, so an unknown timezone escaped
  `ProjectionParams` validation; it is now re-raised as `ValueError`.
- Re-exporting the moved snapshot rules from `app.services.snapshots`
  (`import x as x`) fails Ruff `PLC0414`; the two importers now import from
  `app.domain.snapshot_rules`.
- From the browser check: a negative amount in the cliff banner wrapped
  between its minus sign and its digits (amounts are now unbreakable), the
  curves are drawn as step lines, and the lookahead band is labelled.
- `App.test.tsx` expected Accounts as the first tab; it now expects Overview
  and serves `/sts`.

## Milestone 6: what exists

- **Migration `0006_savings_goals_and_csv_import`** (through
  `run-migrations.sh`, like every revision):
  - `app.savings_goals` (target, optional date and dedicated account,
    archive flag; active names unique per user ignoring case).
  - `app.planned_savings_allocations` (EARMARK only; PLANNED / COMPLETED /
    SKIPPED).
  - `app.csv_import_batches` (account, filename, SHA-256 of the file,
    PREVIEWED / COMMITTED, row counters) and `app.csv_import_rows` (one row
    per data row with its fingerprint, status, parsed fields, error message
    and created transaction).
  - `app.transactions.import_batch_id` (nullable, composite FK
    `ON DELETE SET NULL (import_batch_id)`).
  - Forced RLS with the fail-closed owner policy on all four tables;
    `fde_rls_user` gets `SELECT, INSERT, UPDATE` and never `DELETE`.
  - See [DATA_MODEL.md](DATA_MODEL.md).
- **Milestone 5 open item 10 closed:** voiding a transaction that settles an
  occurrence reopens the occurrence (`PENDING`, all six settlement columns
  cleared) in the same RLS transaction
  (`ScheduledOccurrenceRepository.reopen_matched_to`, called from
  `TransactionService.void`).
- **Pure domain module** `backend/app/domain/csv_import.py`: 2 MiB / 2,000-row
  limits, strict UTF-8 (BOM stripped), header auto-detection (signed amount
  with optional type column, or debit/credit columns), INR parsing (`₹`,
  `INR`, `Rs`, Western and Indian grouping), day-first and ISO dates, the
  SHA-256 row fingerprint with an in-file occurrence index, and duplicate
  marking against existing non-voided transactions. `Decimal` only.
- **Backend:**
  - Models, repositories and services for goals (totals computed in SQL),
    allocations, and CSV preview and commit (batch locked `FOR UPDATE`,
    account `FOR NO KEY UPDATE`, categories `FOR SHARE`; duplicates
    re-checked at commit; all transactions created in one batched insert).
  - 11 routes under `/savings-goals`, `/savings-allocations` and
    `/imports/csv`, all with `CurrentUser` + `RlsSession` + `ActiveProfile`.
    The preview reads the raw `text/csv` body through a streaming 2 MiB cap.
  - `TransactionResponse` gains `import_batch_id`.
  - See [API_CONTRACTS.md](API_CONTRACTS.md).
- **Frontend:**
  - Typed client functions with shape guards for goals, allocations and
    imports. `apiRequest` can send a raw body with its own content type (the
    CSV file); `Transaction` gains `import_batch_id`.
  - "Savings" tab: create, edit, archive/unarchive goals with a progress bar
    and totals; "Show archived goals"; per-goal allocations list with a
    status select (Planned / Completed / Skipped) and an add-allocation form;
    archived goals are read-only.
  - "Import CSV" tab: choose an account and a file (over 2 MB refused before
    upload), preview with Valid / Duplicate / Error badges and a per-row
    import checkbox, Commit Import, a confirmation with the imported count,
    and a "Recent imports" list that reopens any batch.
- **CI:** the round trip now starts with `0005` → head (Milestone 6 alone)
  and asserts the head is `0006_savings_goals_and_csv_import`.

### Deviations and decisions (Milestone 6)

1. **Three hardening CHECKs** beyond the brief's DDL:
   `ck_csv_import_batches_row_counts` (counters add up, imported ≤ valid),
   `ck_csv_import_rows_parsed_fields` (ERROR rows have a message, other rows
   all four parsed fields) and `ck_csv_import_rows_created_transaction` (only
   IMPORTED rows point at a transaction).
2. **Abbreviated FK names** to stay within 63 bytes:
   `fk_planned_savings_allocations_user_id_source_acct_id_accounts` (62) and
   `fk_csv_import_rows_user_id_created_txn_id_transactions`.
3. **Raw `text/csv` preview body** with `account_id` and `filename` as query
   parameters, instead of `multipart/form-data`: `python-multipart` is not a
   dependency, and a raw body lets the server cap the upload while streaming.
   Other media types are 415 `UNSUPPORTED_MEDIA_TYPE`.
4. **`FAILED` is never written.** The status is allowed by the CHECK, but a
   commit either succeeds completely or rolls back, so a batch stays
   `PREVIEWED` after any refusal.
5. **`progress_pct` = (PLANNED + COMPLETED) / target**, rounded half-up to
   two decimals and **not capped** at 100; SKIPPED allocations count nowhere.
   The UI bar is clamped to 100 %.
6. **Duplicates are re-checked at commit**, so a second batch previewed
   before the first was committed cannot import the same rows twice.
   Voiding an imported transaction makes its row importable again.
7. **A category archived after the preview is dropped** at commit (the
   transaction is uncategorised) rather than failing the whole import.
8. **An archived goal freezes its allocations** (409 `GOAL_ARCHIVED` on add
   and on change); the list still works.
9. **Parser choices not fixed by the brief:** `DR`/`CR` type aliases; `Rs`
   besides `₹` and `INR`; parentheses mean negative; in debit/credit mode a
   zero cell counts as empty; titles are whitespace-collapsed and truncated
   to 160 characters; an ERROR row records only the first problem found;
   `row_number` counts data rows (header excluded, blank lines skipped);
   a cell after the last header column is an error; dates are ISO or
   day-first (`DD/MM/YYYY`, `DD-MM-YYYY`) only.
10. **Goal names are unique ignoring case** among active goals (index on
    `lower(name)`), and archiving frees the name.
11. **Additions to the brief's endpoint list:** `limit`/`offset` on
    `GET /imports/csv`; `import_batch_id` in every transaction response.

### Milestone 6 verification (2026-12-20, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256`) and newly generated passwords, using the PostgreSQL 16.16
binaries kept from Milestone 4 (no new download). `init-roles.sh` (unchanged)
completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| `SELECT version()` | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004 → 0005 → 0006`; post-migration "verified (no lingering membership, no CREATE on app)" |
| `run-migrations.sh downgrade 0005…` / `upgrade head` / `current` | **PASS**: `0006 → 0005 → 0006`, `0006_savings_goals_and_csv_import (head)`; verified after each run (`exit=0` ×3) |
| `run-migrations.sh downgrade base` / `upgrade head` | **PASS**: `0006 → … → base → … → 0006`, then `current` = head; verified after each run (`exit=0` ×3) |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 137 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 137 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16) | **PASS**: **953 passed** in 406.77 s (715 before Milestone 6; 238 new: `test_csv_import` 89, `test_m6_schemas` 68, `test_m6_schema_rls` 64, `test_m6_api` 17; `test_alembic` round trip extended with 0006 → 0005 → head) |
| Catalog: tables | `savings_goals`, `planned_savings_allocations`, `csv_import_batches`, `csv_import_rows`: owner `fde_migrator`, `relrowsecurity = t`, `relforcerowsecurity = t` |
| Catalog: policies | one `<table>_owner_isolation` each: `PERMISSIVE`, `{fde_rls_user}`, `ALL`, `USING` = `WITH CHECK` = the fail-closed predicate; 16 policies in `app` |
| Catalog: privileges | `fde_rls_user`: `INSERT, SELECT, UPDATE` on all four (`DELETE = f`); no `PUBLIC`/`anon`/`authenticated` grants; no other grantee besides the owner |
| Catalog: `transactions.import_batch_id` | `import_batch_id uuid`, nullable |
| Catalog: FK actions | `confdeltype = n` with `confdelsetcols` `{dedicated_account_id}`, `{source_account_id}`, `{parsed_category_id}`, `{created_transaction_id}`, `{import_batch_id}`; the other 7 FKs `a` (no action) |
| Catalog: CHECKs / indexes | 18 CHECKs including the three hardening ones; `ux_savings_goals_user_id_active_name` (`lower(name)`, `WHERE NOT is_archived`), allocation-date and fingerprint indexes; longest name 62 bytes |
| Catalog: provisioning | `fde_migrator` validator memberships **0**; validator `CREATE` on `app` **f**; functions in `app` unchanged (2) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 177 tests in 23 files (149 before Milestone 6) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 548.67 kB, over its 500 kB advisory limit; not an error) |
| Live API smoke over HTTP | **NOT RUN** for M6 (the 17 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff and the kept logs |
| Cleanup | Server stopped (`pg_ctl stop -m fast`); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Fixes made during verification:

- A 500-digit amount raised `decimal.InvalidOperation` in the parser; integer
  digits are now bounded (at most 12) before `Decimal` is used.
- The test for the 2 MiB cap first padded one field past the `csv` module's
  field limit; it now pads with blank lines.
- PostgreSQL reports the first failing CHECK in name order, so negative
  `total_rows`/`valid_rows` fail on `ck_csv_import_batches_row_counts`; the
  tests now expect that and also pin every CHECK definition.
- `tests/unit/test_m4_schemas.py` builds a `TransactionResponse` and now
  passes `import_batch_id=None` (the field is required in responses).
- `test_alembic.py` expected head `0005`; updated for `0006` (16 policies,
  `import_batch_id` present) with a new `0006 → 0005 → head` step.
- An accidental `npx prettier --write src` (the project has no Prettier
  configuration) restyled every frontend file; all tracked files were
  restored from `HEAD` and only the Milestone 6 edits re-applied.

## Milestone 5: what exists

- **Migration `0005_budgets_recurring_occurrences`** (through
  `run-migrations.sh`, like every revision):
  - `app.budgets` (one limit per category and month, `month_start` on day 1,
    `limit_inr > 0`).
  - `app.recurring_rules` (cadence, anchor, optional end, `INCOME` certainty,
    `is_active`).
  - `app.scheduled_occurrences` (four statuses with the ADR-0009 status
    coupling CHECK, partial unique indexes for rule/date and matched
    transaction).
  - Tenant-safe composite FKs; the nullable ones use
    `ON DELETE SET NULL (<column>)`.
  - Forced RLS with the fail-closed owner policy on all three tables.
    `fde_rls_user`: `SELECT, INSERT, UPDATE, DELETE` on budgets;
    `SELECT, INSERT, UPDATE` on rules and occurrences.
  - See [DATA_MODEL.md](DATA_MODEL.md).
- **Pure domain modules:**
  - `backend/app/domain/recurrence.py`: anchor-relative dates with month-end
    clamping (no drift), inclusive `end_date`, the materialization window.
  - `backend/app/domain/reconciliation.py`: deterministic 0–100 scoring
    (amount 45, date 30, account 15, category + title 10), bands HIGH/MEDIUM/
    LOW, stable tie ordering; `Decimal` and `Fraction` only.
- **Backend:**
  - Models, repositories and services for budgets (spent computed in SQL:
    EXPENSE − REFUND, voided excluded), recurring rules (validation +
    idempotent materialization on every write) and occurrences (one-offs,
    candidates, settle with a transaction, manual settlement, skip).
  - `app/services/clock.py`: `local_today(timezone)` gives "today" in the
    profile timezone; tests pin it.
  - 14 routes under `/budgets`, `/recurring-rules` and `/occurrences`, all
    with `CurrentUser` + `RlsSession` + `ActiveProfile`.
  - See [API_CONTRACTS.md](API_CONTRACTS.md).
- **Frontend:**
  - Typed client functions with shape guards for budgets, rules,
    occurrences and match candidates.
  - "Budgets" tab: month picker, limit form (active expense categories
    without a limit), per-category spent / remaining, a pace bar with a
    month-progress marker and an On track / Ahead of pace / Over budget badge,
    edit and delete (confirmation).
  - "Recurring" tab: Overdue and Upcoming (next 60 days) pending items, a
    scored match picker, manual settlement form, skip with confirmation; rules
    list with deactivate/reactivate and "Show inactive"; new-rule form
    (certainty only for income).
- **CI:** the round trip now starts with `0004` → head (Milestone 5 alone)
  and asserts the head is `0005_budgets_recurring_occurrences`.

### Deviations and decisions (Milestone 5)

1. **Certainty CHECK hardening.** The brief's literal
   `rule_type = 'INCOME' AND certainty IN (...)` accepts an INCOME row with a
   NULL certainty (a CHECK passes on NULL). Both certainty CHECKs add
   `certainty IS NOT NULL`. Found by a test.
2. **FK name abbreviated.** The matched-transaction FK name would be 68
   bytes and PostgreSQL truncates at 63, so it is
   `fk_scheduled_occurrences_user_id_matched_txn_id_transactions`. A test
   guards the length of every M5 constraint and index name.
3. **Materialization window** `[max(anchor, today − 31 d), today + 372 d]`
   in the profile timezone. The 31-day lookback lets a rule created a few
   days late still show the date it just missed as overdue.
4. **Rule edits move only future PENDING rows.** Rows still on the schedule
   follow the new account, category, title, amount and certainty; rows no
   longer on it (or all of them when deactivated) become `SKIPPED` with an
   explanatory note. Overdue PENDING, settled and skipped rows are never
   changed. Limitation: reactivating a rule cannot revive an auto-skipped
   date, because the unique `(user_id, rule_id, expected_date)` row already
   exists; the user can add a one-off instead.
5. **`rule_type` is immutable** (422 on PATCH). Changing EXPENSE ↔ INCOME
   would invalidate certainty and every linked occurrence.
6. **Candidate window ±31 days, at most 25 candidates.** Not fixed by the
   brief.
7. **`TRANSACTION_TYPE_MISMATCH` (422)** also covers refunds and transfer
   legs: an EXPENSE occurrence is settled only by an EXPENSE transaction.
   `TRANSACTION_VOIDED` (409) reuses the Milestone 4 code.
8. **Additions to the brief's endpoint list:** `GET /recurring-rules/{id}`,
   `GET /occurrences/{id}`, the `rule_id` and `offset` list filters, the
   computed `is_overdue` field and the `materialized` summary on rule writes.
9. **Manual settlement** cannot be dated after today in the profile
   timezone (`SETTLEMENT_DATE_IN_FUTURE`). The server stores the profile
   timezone in `settlement_timezone`; the request has no timezone field.
10. **`ACCOUNT_ARCHIVED` friendly text** now also mentions scheduling items.

### Milestone 5 verification (2026-12-20, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256`) and newly generated passwords, using the PostgreSQL 16.16
binaries kept from Milestone 4 (no new download). `init-roles.sh` (unchanged)
completed ("bootstrap complete").

| Check | Result |
|-------|--------|
| `SELECT version()` | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh upgrade head` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004 → 0005`; post-migration "verified (no lingering membership, no CREATE on app)" |
| `run-migrations.sh downgrade 0004…` / `upgrade head` / `current` | **PASS**: `0005 → 0004 → 0005`, `0005_budgets_recurring_occurrences (head)`; verified after each run (`exit=0` ×3) |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 120 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 120 source files |
| `uv run pytest -v` (unit + integration, real PG 16.16) | **PASS**: **715 passed** in 266.37 s (514 before Milestone 5; 201 new: `test_m5_schema_rls` 57, `test_m5_api` 18, `test_recurrence` 17, `test_reconciliation` 49, `test_m5_schemas` 60; `test_alembic` round trip extended with 0005 → 0004 → head) |
| Catalog: tables | `budgets`, `recurring_rules`, `scheduled_occurrences`: owner `fde_migrator`, `relrowsecurity = t`, `relforcerowsecurity = t` |
| Catalog: policies | one `<table>_owner_isolation` each: `PERMISSIVE`, `{fde_rls_user}`, `ALL`, `USING` = `WITH CHECK` = the fail-closed predicate |
| Catalog: privileges | `fde_rls_user`: `DELETE, INSERT, SELECT, UPDATE` on budgets; `INSERT, SELECT, UPDATE` on rules and occurrences (`DELETE = f`). No other grantee besides the owner |
| Catalog: FK actions | `confdeltype = n` with `confdelsetcols` `{category_id}` (rules), `{category_id}`, `{rule_id}`, `{matched_transaction_id}` (occurrences); every other FK `a` (no action) |
| Catalog: CHECKs / indexes | 12 CHECKs incl. hardened certainty and the status coupling; partial unique `ux_…_rule_id_expected_date` and `ux_…_matched_transaction_id`; longest name 60 bytes |
| Catalog: provisioning | `fde_migrator` validator memberships **0**; validator `CREATE` on `app` **f**; functions in `app` unchanged (2) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 149 tests in 19 files (114 before Milestone 5) |
| `npm run build` | **PASS** (Vite warns that the main chunk is 524.51 kB, over its 500 kB advisory limit; not an error) |
| Live API smoke over HTTP | **NOT RUN** for M5 (the 18 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |
| Password scan | The 5 generated passwords: **0** hits in the repository working tree, the saved diff and the kept logs |
| Cleanup | Server stopped (`pg_ctl stop -m fast`); 0 listeners on 55432; 0 `postgres` processes. Data directory and the credentials file deleted. The PG 16.16 binaries are **kept** in the scratch folder outside the repository |

Fixes made during verification:

- The literal certainty CHECK accepted `INCOME` with NULL certainty
  (deviation 1), and the 68-byte FK name was truncated (deviation 2).
- `test_alembic.py` expected head `0004`; updated for `0005`.
- mypy: a schema-test helper parameter widened to `str | None`.
- ESLint: a loading-state reset moved out of an effect; the deprecated
  `FormEvent` type is no longer used.

## Milestone 4: what exists

- **`infra/postgres/run-migrations.sh`**: the v1.3.1 Section 1.2 sequence
  around every Alembic command.
  - Pre-migration `GRANT fde_integrity_validator TO fde_migrator WITH ADMIN
    FALSE, INHERIT FALSE, SET TRUE`.
  - `alembic <args>` as `fde_migrator`.
  - An `EXIT` trap that always revokes the membership, then fails closed
    unless the catalog shows zero memberships, no validator `CREATE` on
    `app`, and a correctly owned and hardened function.
  - Used by CI, by the integration tests and for local development (README).
- **Migration `0004_transactions_transfers_decisions`**:
  - Creates `app.transfers`, `app.transactions` (PG16 column-list FK
    `ON DELETE SET NULL (category_id)`, partial unique leg index, query
    index) and `app.snapshot_transaction_decisions` (account-aware composite
    FKs).
  - Creates the validator-owned `SECURITY DEFINER` function
    `app.trg_verify_transfer_balance()` (`search_path = ''`, `FDE02`) and
    attaches it as `DEFERRABLE INITIALLY DEFERRED` constraint triggers on
    transfers and transactions.
  - Validator `SELECT` grants and RLS `SELECT` policies; `SELECT, INSERT,
    UPDATE` for `fde_rls_user` (never `DELETE`); forced RLS.
  - A fail-closed verification block and a clean downgrade (drops the
    function as its owner).
  - See [DATA_MODEL.md](DATA_MODEL.md).
- **Backend:**
  - Models; repositories; services for transactions (type-derived direction,
    account and category checks, PATCH, atomic void), transfers (header +
    two legs in one transaction, both accounts locked `FOR SHARE` in id order,
    atomic void of header and legs) and snapshot decisions (upsert).
  - 10 routes under `/transactions`, `/transfers` and
    `/accounts/{id}/snapshots/{id}/decisions`, all with `CurrentUser` +
    `RlsSession` + `ActiveProfile`.
  - `PositiveInrAmount`.
  - `get_rls_session` maps an `FDE02` raised at COMMIT to
    `500 TRANSFER_INTEGRITY_VIOLATION`.
  - See [API_CONTRACTS.md](API_CONTRACTS.md).
- **Frontend:**
  - Typed client functions for transactions, transfers and decisions, with
    response shape guards.
  - A "Transactions" tab: filters (account, type, show voided); a list with
    `formatINR` amounts signed by direction plus type and status badges;
    forms for expense, income or refund (only active accounts and matching
    categories) and for transfers.
  - Void with a confirmation dialog and optional reason (a transfer leg voids
    its transfer). Friendly messages for every new error code.
- **CI:**
  - Installs or verifies the PostgreSQL 16 client.
  - Migrates through `run-migrations.sh`; Pytest gets `PG*` variables for the
    script.
  - The round trip runs `0003` → head → `0002` → head → `0001` → head → base
    → head through the script, then asserts zero lingering memberships.

### Deviations and decisions (Milestone 4)

1. **Validator context is fail-closed.** The function raises `FDE02` when
   `app.current_user_id` is unset or belongs to another user, because RLS
   would otherwise hide the rows it must check. Any change to transfer data
   outside the owner's RLS transaction (including by the bootstrap superuser)
   is rejected. The Milestone 11 deletion pipeline must take this into
   account (Open item 7).
2. **Temporary `EXECUTE` for `fde_migrator`.** PostgreSQL requires `EXECUTE`
   on the trigger function to run `CREATE TRIGGER`. Inside revision `0004`,
   the validator grants `EXECUTE` to `fde_migrator` and revokes it again
   before the transaction commits. The revision and the wrapper both verify
   that only the owner holds `EXECUTE`.
3. **Membership options.** The brief's `WITH INHERIT FALSE, SET TRUE` is
   written as `WITH ADMIN FALSE, INHERIT FALSE, SET TRUE`: no ADMIN OPTION,
   made explicit. The post-phase revokes every grant of that membership
   (`GRANTED BY` each grantor), not just the one it made.
4. **Commit-time integrity failure → 500.** An `FDE02` can come only from a
   server bug (the API always writes balanced transfers), so it is
   `500 TRANSFER_INTEGRITY_VIOLATION`, not a 4xx. Nothing is saved.
5. **Choices the brief left open:**
   - Transaction create accepts `status` `POSTED` (default) or `PENDING`.
   - Dates are bounded to 2000–2999, with no future-date restriction.
   - PATCH and void stay allowed on archived accounts and categories; only
     creation is blocked.
   - `from_date > to_date` → 422.
   - An explicit `status` filter overrides `include_voided`.
   - Transfer leg titles are "Transfer to {to}" / "Transfer from {from}".
   - Transfer void takes an optional `void_reason`, applied to both legs.
   - The transfer response includes `out_transaction_id` /
     `in_transaction_id`.
   - Decisions always return 200 (upsert keeps the `id`) and are allowed on
     voided transactions.
   - Same-account transfers are rejected by the schema (422) as well as by a
     database CHECK.
6. **Integration tests migrate through the wrapper.** The `migrated` fixture
   and `test_alembic.py` call `run-migrations.sh` (`FDE_ALEMBIC_PYTHON` =
   the test interpreter), so integration tests now need `bash` and `psql`.
   A bare in-process `alembic upgrade head` fails at `0004` ("permission
   denied to set role") and changes nothing; a test asserts exactly this.
7. **Shared friendly message.** The existing `ACCOUNT_ARCHIVED` message was
   generalised ("…before recording a balance or adding transactions"),
   because the same code now covers transactions and transfers.
8. **Re-downloaded binaries.** The kept PostgreSQL 16.16 binaries were gone
   from the scratch folder (every directory was empty). With the user's
   approval, the official EDB zip was downloaded again and its SHA-256
   checked (`5c0d06f3…bffc57a9f`, matching). Only `bin`, `lib` and `share`
   were extracted.

### Milestone 4 verification (2026-12-20, PostgreSQL 16.16)

The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256`) and newly generated passwords. `init-roles.sh` (unchanged)
ran with `exit=0`.

| Check | Result |
|-------|--------|
| `SELECT version()` | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `bash infra/postgres/run-migrations.sh` on the fresh database | **PASS**: `→ 0001 → 0002 → 0003 → 0004`; post-migration "verified (no lingering membership, no CREATE on app)" |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 96 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 96 source files |
| `run-migrations.sh upgrade head` / `current` | **PASS**: `0004_transactions_transfers_decisions (head)`; membership revoked and verified after each run |
| `uv run pytest -v` (unit + integration, real PG 16.16) | **PASS**: **514 passed** in 179.85 s (400 before Milestone 4; 114 new: `test_m4_schema_rls` 45, `test_transactions_api` 32, `test_m4_schemas` 36, `test_alembic` +1). Includes the round trip head → 0003 → (in-process upgrade refused) → head → 0002 → head → 0001 → head → base → head, all through `run-migrations.sh` |
| Catalog: `pg_proc` | `app.trg_verify_transfer_balance()` owner `fde_integrity_validator`, `prosecdef = t`, `proconfig = {"search_path=\"\""}`, `EXECUTE` held by the owner only; `PUBLIC`, `fde_migrator` and `fde_rls_user` have no `EXECUTE` |
| Catalog: memberships / schema | `fde_migrator` in `fde_integrity_validator`: **0**; validator `CREATE` on `app`: **f** |
| Catalog: privileges | `fde_rls_user`: `SELECT, INSERT, UPDATE`, `DELETE = f` on all three tables; validator: `SELECT` on transfers and transactions only |
| Catalog: FK action | `fk_transactions_user_id_category_id_categories`: `confdeltype = n`, `confdelsetcols = {4}` (`category_id`), `ON DELETE SET NULL (category_id)` |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 114 tests in 14 files (74 before Milestone 4) |
| `npm run build` | **PASS** |
| Live API smoke over HTTP | **NOT RUN** for M4 (the 32 API tests drive the real app and PG 16.16 through TestClient) |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |

Fixes made during verification:

- `PLR0913`/`PLR0917`: decision ids are passed as one `DecisionKey`, and
  the list endpoints keep an explained `noqa` (one parameter per query filter).
- A test expected JSON integer amounts to be rejected. They are accepted by
  design (M3 money type); the test now uses a float.

## Milestone 3: what exists

- **Migration `0003_accounts_categories_snapshots`** (run as `fde_migrator`).
  It creates `app.accounts`, `app.categories` and `app.balance_snapshots` with
  the exact columns, CHECKs, `UNIQUE (user_id, id)`, FKs to `user_profiles`,
  partial unique name indexes, the composite FK
  `(user_id, account_id) → accounts (user_id, id)`,
  `UNIQUE (user_id, account_id, id)` and the anchor index.
  - Trigger function `app.trg_reject_future_snapshot_boundary()`:
    `SET search_path = ''`, `BEFORE INSERT OR UPDATE`, SQLSTATE `FDE01`
    when the boundary is more than 5 s ahead of `clock_timestamp()`.
  - Grants: `SELECT, INSERT, UPDATE` on accounts and categories;
    `SELECT, INSERT` on snapshots. `REVOKE ALL` from
    `PUBLIC`/`anon`/`authenticated`.
  - RLS enabled and forced, with one fail-closed owner policy per table.
  - Clean `downgrade()`.
  - See [DATA_MODEL.md](DATA_MODEL.md).
- **Shared money type** `app/api/v1/schemas/money.py` (`InrAmount`,
  `NonNegativeInrAmount`, `format_inr`). The profile schema now uses it too.
- **Snapshot rules** (`app/services/snapshots.py`):
  - `cutoff_rank` and `normalized_effective_at` per boundary mode, DST-exact.
  - AS_OF local-date check (422 `SNAPSHOT_DATE_MISMATCH`).
  - Service future guard plus translation of the trigger's `FDE01` (both
    give 422 `SNAPSHOT_BOUNDARY_IN_FUTURE`).
  - Anchor ordering and resolution, and the freshness classifier
    (FRESH < 7 d ≤ WARNING < 30 d ≤ CRITICAL; MISSING).
- **Endpoints:** accounts (POST/GET list/GET/PATCH), snapshots (POST/GET
  under an account), categories (GET with idempotent seeding of 14 starter
  categories, POST, PATCH).
  - All routes use `CurrentUser` + `RlsSession` + `ActiveProfile`.
  - Foreign, unknown or malformed ids give 404.
  - See [API_CONTRACTS.md](API_CONTRACTS.md).
- **Frontend:**
  - Typed `apiClient.ts` functions with response shape guards.
  - Signed-in tabs "Accounts & Balances" (default), "Categories" and
    "Profile".
  - The Accounts panel shows each account with its type, latest balance
    (`formatINR`, exact from the decimal string, including negatives), basis,
    boundary mode, date and timezone, and a freshness badge (`Fresh`,
    `Stale · 7d+`, `Critical · 30d+`, `No snapshot`). It supports create,
    edit, archive/unarchive and "Show archived".
  - The Record Snapshot form has all 3 modes and AVAILABLE/LEDGER. API errors
    appear inline, including a clear message plus the code for
    `SNAPSHOT_BOUNDARY_IN_FUTURE`.
  - The Categories panel groups Expense and Income, with a starter tag,
    add, and archive/unarchive.
- **CI:** the Alembic smoke now also runs `downgrade 0002_user_profiles_and_rls`
  → `upgrade head`.

### Deviations and decisions (Milestone 3)

1. **`app.alembic_version.version_num` is widened to `varchar(64)` inside
   `0003`.** The mandated revision id `0003_accounts_categories_snapshots`
   is 34 characters, and Alembic creates the column as `varchar(32)`, so the
   upgrade failed with `StringDataRightTruncation`.
   - The `ALTER` is conditional (only when the column is shorter than 64),
     so a re-upgrade never takes an exclusive lock.
   - The wider column is **kept on downgrade**: the 34-character id is
     still in the row while the downgrade runs. `test_alembic.py` covers
     both a fresh `varchar(32)` table and an already-widened one.
2. **Extra CHECK `ck_balance_snapshots_as_of_effective_at`**: for
   `AS_OF_TIMESTAMP`, `normalized_effective_at` must equal
   `snapshot_time_at`. This makes the documented derivation a DB invariant.
3. **Starter seeding condition:** seed only while the user has **no**
   `is_system` category (archived ones count). An archived starter is never
   resurrected; seeding uses a partial-index UPSERT, so concurrent first
   requests seed once.
4. **Malformed path ids return 404**, not 422. This matches "unknown ids
   return 404" and avoids revealing anything.
5. **New error code 422 `SNAPSHOT_DATE_MISMATCH`** for an AS_OF instant whose
   local date (in `snapshot_timezone`) differs from `snapshot_date`.
6. **`GET .../snapshots?limit=` (1..500, default 100)**, added to bound the
   response.
7. **Snapshot balances are signed.** Overdrafts are allowed (a numeric(14,2)
   range check only). Profile `safety_buffer_inr` stays non-negative.
8. **AS_OF in the UI** sends the exact instant (`toISOString()`), the
   datetime-local date, and the **browser** timezone. START/END modes send
   only the date, so the server applies the profile timezone.
9. **Snapshot creation locks the account `FOR SHARE`** in the RLS
   transaction, so a concurrent archive cannot interleave with the
   archived check.
10. **`EXECUTE` on the trigger function is revoked from `PUBLIC`.** Triggers
    still fire, and nobody can call the function directly.
11. **Lockout test setup** again uses the test-only bootstrap superuser (see
    Milestone 2 deviation 1).
12. **API timestamps are rendered in UTC (`Z`)** for every resource,
    including `GET`/`PATCH /me`, which previously echoed the DB session
    offset (`+05:30`). The instant is unchanged. The frontend parses ISO
    strings and is unaffected.
13. `init-roles.sh` is unchanged. Nothing from Milestone 4+ was added: no
    transactions, transfers, `snapshot_transaction_decisions`, CSV import,
    budgets, recurrence, goals, STS, EMI, deletion worker, credit-card
    sub-ledgers or multi-currency.

### Milestone 3 verification (2026-12-14, PostgreSQL 16.16)

The same extracted official EDB binaries were reused (no re-download).
The throwaway server ran on `127.0.0.1:55432` with a fresh `initdb`
(`scram-sha-256`) and newly generated passwords. `init-roles.sh` (unchanged)
ran with `exit=0`.

| Check | Result |
|-------|--------|
| `SELECT version()` | `PostgreSQL 16.16, compiled by Visual C++ build 1944, 64-bit` |
| `uv run ruff check .` | **PASS**: All checks passed! |
| `uv run ruff format --check .` | **PASS**: 76 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 76 source files |
| `uv run alembic downgrade 0002_user_profiles_and_rls` → `upgrade head` → `current` | **PASS**: `0003 → 0002`, `0002 → 0003`; `0003_accounts_categories_snapshots (head)` |
| `uv run pytest -v` (unit + integration, real PG 16.16) | **PASS**: **400 passed** (238 before Milestone 3; 162 new: `test_m3_schema_rls` 36, `test_accounts_api` 36, `test_categories_api` 7, `test_m3_schemas` 57, `test_snapshot_rules` 26). Includes the Alembic round trip head → 0002 → head → 0001 → head → base → head |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 74 tests in 11 files (44 before Milestone 3) |
| `npm run build` | **PASS** |
| Live smoke: uvicorn + real PG 16.16 + loopback JWKS (ephemeral ES256 key) | `/health` 200; `/accounts` with no token: 401. A creates an account: 201 `MISSING`; duplicate name (other case): 409 `ACCOUNT_NAME_CONFLICT`. END_OF_DAY snapshot for yesterday (IST): 201 `"125000.50"`, rank 3, `…T18:29:59.999999Z`. START_OF_DAY 3 days ahead: 422 `SNAPSHOT_BOUNDARY_IN_FUTURE`. Account then `FRESH`. Categories: 14 seeded, still 14 on the second call. B: GET and POST-snapshot on A's account both 404; B's list is empty. After `deletion_requested_at` was set: A gets 403 `ACCOUNT_DELETION_IN_PROGRESS` on accounts and categories, B still 200. JWKS fetched once. **0** JWT fragments in the uvicorn log |
| UI in a browser against a real Supabase project | **NOT RUN** (no Supabase project credentials). Covered by component tests with a fake auth gateway |

Fixes made during verification:

- SQLAlchemy 2.1 deprecates `.distinct(col)`, which became a 500 under
  warnings-as-errors. It now uses `postgresql.distinct_on`.
- An Alembic test held a lock that blocked the `version_num` `ALTER`. The
  `ALTER` is now conditional, and the test rolls back between steps.
- The concurrent-seeding test leaked TestClient engines (a `ResourceWarning`
  during a later test's setup). It now shares one client across threads.

## Verification: 2026-12-13, Windows 11 development machine

Environment:

- Python 3.12.16 (uv 0.13.10); Node 24.22.0 / npm 11.19.1.
- A throwaway **PostgreSQL 16.16** server, from the official EDB Windows
  binaries `postgresql-16.16-1-windows-x64-binaries.zip` (SHA-256
  `5c0d06f3d26a929ecb36dd931409f1e51a4181355794a259b90aae8bffc57a9f`).
  - It ran from a scratch folder **outside** the repository on
    `127.0.0.1:55432`, with `initdb -A scram-sha-256`.
  - Its bootstrap superuser was `fde_bootstrap_admin`, and all passwords
    were generated per run.
  - The server was stopped and its data, binaries and credentials were
    deleted afterwards.
- Docker was not available, so `init-roles.sh` ran through Git Bash with
  `PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD`, the same way the CI idempotency
  step runs it.

| Check | Result |
|-------|--------|
| `init-roles.sh` with `FDE_DELETION_OPERATOR_PASSWORD` unset | **Fails closed**: `exit=1`, `required role password variable(s) missing or empty: FDE_DELETION_OPERATOR_PASSWORD`. No roles or schema created |
| `init-roles.sh` with `FDE_API_ROLE_PASSWORD=""` | **Fails closed**: `exit=1`, same message for `FDE_API_ROLE_PASSWORD` |
| `init-roles.sh` (all four passwords) | **PASS**: `exit=0` |
| `init-roles.sh` again | **PASS** (idempotent): `exit=0` |
| Drift test: membership manually set back to `INHERIT TRUE`, then `init-roles.sh` | **PASS**: converged back to `inherit_option=f, set_option=t` |
| Catalog after bootstrap | 7 roles + `anon`/`authenticated`; NOLOGIN roles have no password; no SUPERUSER/BYPASSRLS; `app` owned by `fde_migrator`; ACL grants `USAGE` only to the 5 frozen roles |
| `uv run ruff check .` | **PASS**: All checks passed |
| `uv run ruff format --check .` | **PASS**: 35 files already formatted (36 after the final audit cleanup) |
| `uv run mypy` (strict) | **PASS**: no issues in 35 source files (36 after the final audit cleanup) |
| `uv run alembic upgrade head` (fde_migrator) | **PASS**: `-> 0001_baseline_app_schema` |
| `uv run pytest` (unit + integration, real PG 16.16) | **PASS**: 84 passed (first verification); **86 passed** after the final audit cleanup (fresh PG 16.16 server, same official zip, SHA-256 re-checked) |
| Role catalog after cleanup | `rolinherit = f` for `fde_api_role`, `fde_deletion_worker`, `fde_deletion_operator`; `t` for `fde_migrator` and the 3 NOLOGIN roles; `fde_api_role → fde_rls_user`: `inherit_option = f`, `set_option = t` |
| Manual drift test after cleanup | The 3 roles and the membership altered to `INHERIT`; `init-roles.sh` re-run (`exit=0`) restored `rolinherit = f` and `f`/`t` |
| `uv run alembic downgrade base` / `current` / `upgrade head` / `current` | **PASS**: empty after downgrade; `0001_baseline_app_schema (head)` after upgrade |
| Catalog after migrations | `app.alembic_version` (+ its PK index) owned by `fde_migrator`; **zero** relations in `public` |
| `npm run lint` / `npm run typecheck` / `npm test` / `npm run build` | **PASS** / **PASS** / **PASS**: 11 tests / **PASS** |
| Live: `GET /api/v1/health` (uvicorn, `fde_api_role`) | **200** `{"status":"ok","database":"connected","environment":"local",…}` with `X-Request-ID`; CORS echoes `http://localhost:5173` |
| Live: CORS preflight from `https://evil.example.com` | **400** `Disallowed CORS origin` (no `Access-Control-Allow-Origin`) |
| Live: browser UI (Vite dev server, `http://localhost:5173`) | Title, tagline and "Backend healthy · database connected · environment local" |
| Live: PostgreSQL stopped, then `GET /api/v1/health` | **503** `DATABASE_UNAVAILABLE` envelope; request id echoed; log records only `error_type: OperationalError` |
| Live: browser UI with the database down | "Backend unavailable: Database connectivity check failed." with `DATABASE_UNAVAILABLE · request <id>` |
| Password scan of logs and repository | No generated password found anywhere |

### Milestone 2 verification (2026-12-13, fresh PostgreSQL 16.16 server)

The same official zip was used, with its SHA-256 re-checked (`5c0d06f3…57a9f`).
The server ran on `127.0.0.1:55432` with newly generated passwords.
`init-roles.sh` ran with `exit=0`.

| Check | Result |
|-------|--------|
| `uv run ruff check .` | **PASS**: All checks passed |
| `uv run ruff format --check .` | **PASS**: 51 files already formatted |
| `uv run mypy` (strict) | **PASS**: no issues found in 51 source files |
| `uv run alembic downgrade base` → `upgrade head` → `current` | **PASS**: runs `0001` then `0002`; `0002_user_profiles_and_rls (head)` |
| `uv run pytest -v` (unit + integration, real PG 16.16) | **PASS**: **238 passed** (86 before Milestone 2) |
| `npm run lint` / `npm run typecheck` | **PASS** / **PASS** |
| `npm test` | **PASS**: 44 tests in 7 files (11 before Milestone 2) |
| `npm run build` | **PASS** |
| Live smoke: uvicorn + real PG 16.16 + loopback JWKS server (ephemeral ES256 key) | `/health` 200 unauthenticated. `/me` with no token, an expired token or the wrong `aud`: 401. Valid token A: 200 with defaults. `PATCH` `"2500.5"` returned `"2500.50"`. `PATCH` `user_id`: 422. Token B sees only its own default row. After `deletion_requested_at` was set: A gets 403 on `GET` and `PATCH`, B still 200. JWKS fetched once over HTTP (then cached). **0** JWT fragments in the uvicorn log |
| Browser sign-in against a real Supabase project | **NOT RUN** (no Supabase project credentials in this environment). Covered by unit tests with a fake auth gateway |
| Password scan (repository + scratch logs, 531 files) | **0** generated passwords found |
| Cleanup | Server stopped (`pg_ctl stop`); ports 8000, 54399 and 55432 free; 0 `postgres` processes. Data directory, credentials file, live-smoke keys and tokens, and the downloaded zip were deleted. The extracted PG 16.16 binaries are **kept** in the scratch folder outside the repository, for Milestone 3 |

Fixes made during verification:

- `hide_input_in_errors=True`, so an invalid `DATABASE_URL` no longer prints
  its password in validation errors.
- Uvicorn's ANSI `color_message` is no longer added to JSON log lines.

Each fix has a unit test.

### Not verified locally, since covered by CI

There is no Docker on the development machine, so these run only in GitHub Actions. All of them passed on
`7d141aa` ([run](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/50873462564)):

- `docker compose up -d --wait` and the image's `/docker-entrypoint-initdb.d` path;
- the container's init failing when a role password is missing;
- the whole workflow, including the `run-migrations.sh` steps and the downgrade / upgrade round trips.

## Acceptance tests AT-01 to AT-54

**AT-01 to AT-54: 54 of 54 PASS** locally (`backend/tests/acceptance/test_acceptance_at01_at54.py`, one
test per item, real PostgreSQL 16.16, 54 passed inside the full run of 1,585 tests). **Caveat:** the frozen
v1.3 acceptance catalogue is not in the repository, so the numbering and wording follow the Milestone 12
brief; compare them with the frozen text before treating them as the frozen acceptance tests (open item 32).
The one place where a brief item is narrower than the system: `AT-19` ("zero `DELETE`") holds for all ledger
data, but `fde_rls_user` may `DELETE` from `app.budgets` (the `DELETE /budgets/{id}` route), and the test
asserts exactly that. The suite also passes in GitHub Actions. It does **not** cover sign-in against a real
Supabase project, the deletion worker against the real Supabase Auth admin API, or the hosted services.

## Open items

1. **Closed:** the first CI run passed on `cbada32` (Milestones 1–3, [run](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/runs/49155682525)).
2. Confirm how `init-roles.sh` maps onto the "6-phase PG 16 provisioning" in
   ADR-0007 against the frozen text.
3. Add the two frozen architecture source files to `docs/architecture/`
   verbatim (currently ABSENT), then re-check the ADR register and docs
   against them.
4. **Closed:** the project owner confirmed signed-in use on the live Vercel
   site through Supabase Auth (reported 2026-12-23). It was a manual check;
   no automated test covers the hosted sign-in.
5. **Closed in Milestone 11:** the profile flag is set by the API in the user's own RLS context; accounts, categories and snapshots are removed by `app.execute_user_purge`. Original: define how the deletion pipeline sets
   `deletion_requested_at` given `FORCE ROW LEVEL SECURITY` (see deviation 1),
   and how it removes accounts, categories and snapshots (no application role
   has `DELETE`).
6. Confirm against frozen v1.3 the Milestone 3 choices marked as deviations
   above (especially the `version_num` widening and the starter category list).
7. **Closed in Milestone 11:** the purge runs in the owner's context, so the validator passes (proven with a 2-leg transfer). Original: delete transfers and their legs inside the owner's RLS
   context (or extend the validator for the deletion executor), because the
   deferred validator rejects transfer changes without `app.current_user_id`.
8. Confirm against frozen v1.3 the Milestone 4 choices listed under
   "Deviations and decisions (Milestone 4)", especially items 1–5.
9. Confirm against frozen v1.3 the Milestone 5 choices listed under
   "Deviations and decisions (Milestone 5)", especially items 3–8.
10. **Closed in Milestone 6:** voiding a transaction that settles an
    occurrence now reopens the occurrence (`PENDING`, settlement columns
    cleared) in the same transaction; proven by
    `test_m6_api.py::test_voiding_a_matched_transaction_reopens_its_occurrence`.
11. **Closed in Milestone 11** (purged by `app.execute_user_purge`). Original: the deletion pipeline must also remove recurring rules and
    scheduled occurrences (no application role has `DELETE` on them).
12. Confirm against frozen v1.3 the Milestone 6 choices listed under
    "Deviations and decisions (Milestone 6)", especially items 3–9.
13. **Closed in Milestone 11** (purged, import rows before transactions). Original: the deletion pipeline must also remove savings goals,
    allocations and CSV import batches and rows (no application role has
    `DELETE` on them); rows reference transactions, so delete import rows
    before transactions.
14. **Closed in Milestone 12:** CSV preview and commit are in the `write_heavy` tier (20 requests per 60 s).
15. Confirm the Milestone 7 rules in FINANCIAL_RULES.md and the choices
    under "Deviations and decisions (Milestone 7)" against frozen v1.3,
    especially the cliff rule (1), transfer netting (5) and the
    remaining-day `d0` overlay of ADR-0002.
16. Consider a `REPEATABLE READ` read-only transaction for `GET /sts` so its
    reads share one snapshot (Milestone 7 deviation 11).
17. `GET /sts` reads every non-voided transaction since each account's
    anchor (all of them for an account without a snapshot); add paging or a
    stored running balance if that grows large.
18. **Closed in Milestone 12:** every tab is a lazy chunk and React and Supabase are vendor chunks. Entry `index` 41.02 kB (was 1,043.85 kB), `vendor-react` 218.22 kB, `vendor-supabase` 218.88 kB, `LineChart` (Recharts) 432.86 kB, the largest panel `SimulatorPanel` 28.00 kB; no chunk is over 500 kB and the build prints no size warning.
19. Find out why the backend suite took about 1,850 s in Milestone 7 against
    407 s in Milestone 6; the new tests account for under 100 s of it. The
    Milestone 8 run took 1,064.86 s for 1,154 tests and the Milestone 9 run
    1,521.84 s for 1,282 tests, both with nothing else running.
20. Confirm the Milestone 8 rules in FINANCIAL_RULES.md and the choices
    under "Deviations and decisions (Milestone 8)" against frozen v1.3 and
    ADR-0010, especially the delayed-purchase rule (8), the EMI overlay
    window (9) and the two schema deviations (1, 2).
21. **Closed in Milestone 11** (purged by `app.execute_user_purge`). Original: the deletion pipeline must also remove purchase scenarios
    (no application role has `DELETE` on `app.purchase_scenarios`).
22. **Closed in Milestone 12:** `StsCurveChart` draws "Lookahead" above the plot (top margin 24, label position `top`), like `SimulatorChart`. Checked by code and the build, not by eye in a browser.
23. Confirm the Milestone 9 rules in FINANCIAL_RULES.md and the choices
    under "Deviations and decisions (Milestone 9)" against frozen v1.3,
    especially the budget-spend rule (1), the stale and overdue severities
    (3, 4) and the duplicate threshold (6).
24. `GET /alerts` reads the same inputs as `GET /sts` plus a ledger window,
    so open items 16 (one read snapshot) and 17 (paging or a stored running
    balance) apply to it as well.
25. Confirm the Milestone 10 choices under "Deviations and decisions
    (Milestone 10)" against frozen v1.3 and ADR-0009, especially the
    separately committed profile provisioning (1), the request-hash
    definition (2), the commit-time failure case (5) and the
    `request_id` truncation (6).
26. Expired `app.idempotency_keys` rows are re-claimed in place but never
    purged (no application role has `DELETE`); add a purge job (for example
    for rows expired more than 7 days ago) with Milestone 11 or 12.
    **Still open after Milestone 12** (no purge job was added).
27. **Closed in Milestone 11:** both are purged; no final audit event is written, the `COMPLETED` deletion request is the non-personal record (deviation 7). Original: the deletion pipeline must also remove idempotency keys
    and audit events (no application role has `DELETE` on either; audit
    events have no `UPDATE` either), and decide whether a deletion leaves a
    final non-personal audit record.
28. Wire `Idempotency-Key` onto the remaining writes (account, category,
    budget, recurring-rule, occurrence, savings and scenario-archive routes)
    if frozen v1.3 requires it; Milestone 10 covers the nine high-value
    routes named in the brief.
29. Confirm the Milestone 11 choices under "Deviations and decisions
    (Milestone 11)" against frozen v1.3 and ADR-0009, especially the missing
    FK (1), locking `COMPLETED` accounts (2), the executor policies (3) and
    the in-routine Step 3 backoff (4).
30. Run the deletion worker against a real Supabase project (service role
    key). Its Render service is written in `render.yaml` but commented out,
    because background workers need a paid plan.
31. **Partly closed:** the Account & Privacy view has been opened in a real
    browser with simulated data. A real deletion request and its live status
    have not been seen in one.
32. Compare the `AT-01` to `AT-54` wording and numbering in
    `test_acceptance_at01_at54.py` with the frozen v1.3 acceptance catalogue.
33. Rate limiting is per API process. `render.yaml` runs one instance with
    `--proxy-headers`, so the limits hold today; scaling out would need a
    shared store.
34. Python dependencies have not been audited: `pip-audit` has not been run
    locally, and CI does not run it.
35. **Closed:** the app is deployed on Vercel, Render and Supabase.
    [DEPLOYMENT.md](DEPLOYMENT.md) lists what was checked and what was not.
36. Take regular backups. ADR-0008 asks for a weekly `pg_dump`; no scheduled
    job is defined in this repository.
