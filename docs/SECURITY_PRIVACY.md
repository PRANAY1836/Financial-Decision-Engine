# Security & Privacy

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Implemented in Milestones 1–4

| Control | Where | Verified by |
|---------|-------|-------------|
| No committed secrets; `.env*` ignored except `.env.example` (placeholders only) | `.gitignore`, `.env.example` | Repository scan (see PROJECT_STATUS) |
| Role passwords only from env vars or Docker secrets (`*_FILE`); bootstrap fails if any is missing | `infra/postgres/init-roles.sh` | CI step "init-roles.sh fails closed" |
| Passwords passed to psql with `\getenv` (kept off the command line) and quoted with `format('%L')` | `init-roles.sh` | Code review; integration tests authenticate each role |
| NOLOGIN roles have `PASSWORD NULL` | `init-roles.sh` | `tests/integration/test_roles.py` (reads `pg_authid`) |
| `fde_api_role` → `fde_rls_user` membership is `WITH INHERIT FALSE, SET TRUE`: no `fde_rls_user` privilege without `SET LOCAL ROLE` (fail-closed check in bootstrap) | `init-roles.sh` | `test_bootstrap_invariants.py` |
| Role-level `NOINHERIT` on `fde_api_role`, `fde_deletion_worker`, `fde_deletion_operator` (set on creation, converged on every run, fail-closed check); `fde_migrator` stays `INHERIT` | `init-roles.sh` | `test_bootstrap_invariants.py::test_runtime_login_roles_are_noinherit`, `test_bootstrap_drift.py` |
| No SUPERUSER or BYPASSRLS on any application role | `init-roles.sh` (fail-closed DO block) | `test_bootstrap_invariants.py` |
| `app` revoked from `PUBLIC`, `anon`, `authenticated` | `init-roles.sh` | `test_bootstrap_invariants.py` |
| Database port bound to `127.0.0.1` only | `docker-compose.yml` | Inspection |
| Runtime uses `fde_api_role` only; the migrator URL is never read by the app | `app/core/config.py`, `app/db/session.py` | `test_health.py` asserts the role |
| CORS: explicit origins, wildcards rejected, no credentials | `app/core/config.py`, `app/main.py` | `tests/unit/test_config.py`, `test_cors.py` |
| Redacted JSON logs (URL credentials, bearer tokens, secret-looking keys, sensitive headers); uvicorn access log disabled | `app/core/logging.py` | `tests/unit/test_logging.py` |
| Error responses never leak exception text or connection details | `app/core/errors.py`, `health.py` | `test_errors.py`, `test_health.py` |
| `X-Request-ID` validated to block header and log injection | `app/core/middleware.py` | `test_errors.py` |
| OpenAPI and docs disabled in production | `app/main.py` | Inspection |
| CI credentials generated per run (`openssl rand`) and masked | `.github/workflows/ci.yml` | Workflow |
| **M2:** Supabase JWTs verified locally against the cached JWKS (`{SUPABASE_URL}/auth/v1/.well-known/jwks.json`). Only `RS256`/`ES256`; `none`, `HS256` (including public-key-as-HMAC-secret confusion) and any other `alg` rejected. `exp`, `iss`, `aud == authenticated` and a canonical UUID `sub` are required. A key's own algorithm must match the token header | `app/core/auth.py` | `tests/unit/test_auth.py` (19 rejected token kinds × GET/PATCH) |
| **M2:** JWKS cache: TTL `JWKS_CACHE_TTL_SECONDS` (default 600). At most one forced refresh per 30 s for an unknown `kid`; concurrent misses coalesce under a lock. Back-off after a failed fetch; stale keys keep working. Symmetric (`oct`) and non-signing keys are ignored. HTTPS required (http only for loopback); response capped at 256 KiB | `app/core/auth.py`, `app/core/config.py` | `test_auth.py` cache tests, loopback HTTP fetch test |
| **M2:** `401 UNAUTHORIZED` envelope (`WWW-Authenticate: Bearer`) for every auth failure. Only a reason code is logged; the raw token and claims never are | `app/api/deps.py` | `test_auth.py` asserts no token fragment in the response or logs; live smoke (0 fragments in the uvicorn log) |
| **M2:** Per-transaction RLS binding: `SET LOCAL ROLE fde_rls_user` + `set_config('app.current_user_id', uid, true)` before any query; no connection-level state | `app/db/rls.py`, `app/api/deps.py` | `test_me_api.py::test_pooled_connection_never_leaks_role_or_user_between_requests` |
| **M2:** `app.user_profiles`: RLS enabled **and forced**, single owner-isolation policy for `fde_rls_user`, fail-closed when `app.current_user_id` is unset or empty; only `fde_rls_user` has `SELECT, INSERT, UPDATE` (no `DELETE`) | Alembic `0002_user_profiles_and_rls` | `tests/integration/test_user_profiles_rls.py` |
| **M2:** Account-deletion lockout: every authenticated route depends on `get_active_profile`, which returns `403 ACCOUNT_DELETION_IN_PROGRESS` when `deletion_requested_at` is set | `app/api/deps.py`, `app/services/profiles.py` | `test_me_api.py::test_deletion_lockout_blocks_get_and_patch` |
| **M2:** `PATCH /api/v1/me` accepts only the 5 updatable fields (`extra="forbid"`). Money is a decimal string (JSON floats rejected); timezone must be an IANA name | `app/api/v1/schemas/profile.py` | `tests/unit/test_profile_schema.py`, `test_me_api.py` |
| **M2:** Browser uses Supabase **only for Auth**. The raw client is not exported, and ESLint forbids importing `@supabase/*` outside `src/auth/gateway.ts`. Only the public anon key is used in the browser | `frontend/src/auth/gateway.ts`, `frontend/eslint.config.js` | ESLint (verified with a probe file) |
| **M3:** `app.accounts`, `app.categories`, `app.balance_snapshots`: RLS **enabled and forced**. Each has one owner-isolation policy for `fde_rls_user` (same `USING`/`WITH CHECK`), fail-closed when `app.current_user_id` is unset or empty. Grants: `SELECT, INSERT, UPDATE` on accounts and categories; `SELECT, INSERT` only on snapshots (immutable history). No `DELETE` anywhere; `REVOKE ALL` from `PUBLIC`/`anon`/`authenticated` | Alembic `0003_accounts_categories_snapshots` | `tests/integration/test_m3_schema_rls.py` (catalog, policies, privileges for every role, isolation, no DELETE, snapshots not updatable, cross-user insert rejected by policy) |
| **M3:** Tenant-safe composite FK `balance_snapshots (user_id, account_id) → accounts (user_id, id)`: a snapshot can never point at another user's account, even for the superuser (RI checks bypass RLS, so the composite key is what enforces it) | `0003` | `test_composite_fk_rejects_a_snapshot_on_another_users_account`, `test_composite_fk_holds_even_for_the_superuser` (23503) |
| **M3:** IDOR: a foreign, unknown or malformed account/category id gives **404** `NOT_FOUND` (never 403), because the RLS-scoped lookup finds nothing. Snapshot creation locks the account row `FOR SHARE` inside the RLS transaction | `app/api/deps.py::parse_resource_id`, services | `test_accounts_api.py` / `test_categories_api.py` IDOR tests (GET, PATCH, POST/GET snapshots as user B); live smoke |
| **M3:** Write-time future-boundary trigger: `SECURITY INVOKER`, `SET search_path = ''`, schema-qualified `pg_catalog.clock_timestamp()`, `EXECUTE` revoked from `PUBLIC`. It raises SQLSTATE `FDE01`, which the API maps to 422 without leaking DB text | `0003`, `app/services/snapshots.py`, `app/db/errors.py` | `test_m3_schema_rls.py` (trigger definition, direct SQL `now() + interval '1 minute'`, UPDATE path); `test_accounts_api.py::test_database_trigger_rejection_is_translated_to_422` |
| **M3:** Lockout covers every Milestone 3 route (403 `ACCOUNT_DELETION_IN_PROGRESS`) | `ActiveProfile` dependency on each route | `test_deletion_lockout_blocks_every_milestone_3_route` (9 routes) |
| **M3:** The browser still never queries tables directly. Accounts, snapshots and categories go only through the FastAPI client with a Bearer token; money stays a decimal string end to end | `frontend/src/lib/apiClient.ts` | `resourcesApi.test.ts`, panel tests |
| **M4:** `fde_integrity_validator` is provisioned per v1.3.1 Section 1.2. `fde_migrator` gets a membership `WITH ADMIN FALSE, INHERIT FALSE, SET TRUE` only while `infra/postgres/run-migrations.sh` runs, revoked from an `EXIT` trap even on failure. The validator gets `CREATE` on `app` only inside revision `0004`'s transaction. The script then fails closed unless zero memberships remain and the validator has no `CREATE` | `infra/postgres/run-migrations.sh`, `0004` | `test_m4_schema_rls.py::test_migrator_keeps_no_validator_membership_and_validator_cannot_create`; `test_alembic.py` (in-process upgrade without the wrapper fails with "permission denied to set role" and changes nothing; a failing wrapper run still revokes) |
| **M4:** `app.trg_verify_transfer_balance()` is owned by the validator, `SECURITY DEFINER`, `SET search_path = ''`, every name schema-qualified. `EXECUTE` is held by its owner only (no `PUBLIC`, migrator or runtime role). Its reads go through RLS (`SELECT` grant plus its own `FOR SELECT` policies on transfers and transactions only), and it fails closed (`FDE02`) without the owner's `app.current_user_id` | `0004` | `test_validator_function_is_owned_hardened_and_not_public`, `test_validator_reads_only_what_it_checks`, `test_validator_fails_closed_without_the_owner_context` |
| **M4:** DB-enforced transfers ([ADR-0006](decisions/ADR-0006.md)): `DEFERRABLE INITIALLY DEFERRED` constraint triggers re-check every touched transfer at COMMIT. A missing leg, one-sided void, or mismatched amount, date, account or status rolls the whole transaction back. The API maps `FDE02` to `500 TRANSFER_INTEGRITY_VIOLATION` without leaking database text | `0004`, `app/api/deps.py` | `test_m4_schema_rls.py` (12 direct-SQL FDE02 cases at COMMIT); `test_transactions_api.py` (a monkeypatched one-leg transfer and a header-only void both give 500 and leave nothing behind) |
| **M4:** `app.transfers`, `app.transactions`, `app.snapshot_transaction_decisions`: RLS enabled and forced, fail-closed owner policy, `SELECT, INSERT, UPDATE` for `fde_rls_user`, **no `DELETE` for any role** (voided, never deleted; ADR-0009). Tenant-safe composite FKs to accounts, categories and transfers; account-aware FKs on decisions `(user_id, account_id, snapshot_id\|transaction_id)` | `0004` | `test_rls_user_never_has_delete` (×3), `test_other_roles_have_no_table_privileges` (×7), `test_rls_user_cannot_delete_or_truncate`, `test_decision_requires_snapshot_and_transaction_on_the_same_account`, isolation tests |
| **M4:** IDOR: unknown, malformed or another user's transaction, transfer, account, category or snapshot ids give **404**. Category and account rows are locked `FOR SHARE` while a transaction or transfer is created (both accounts in a fixed order) | services, `parse_resource_id` | `test_transactions_api.py` (`test_other_users_transactions_are_404`, `test_decisions_reject_other_accounts_and_users`, transfer ownership) |
| **M4:** Lockout covers all 10 Milestone 4 routes (403 `ACCOUNT_DELETION_IN_PROGRESS`), and nothing is written | `ActiveProfile` | `test_deletion_lockout_blocks_every_m4_route` |
| **M4:** The browser uses only the FastAPI client for transactions, transfers and decisions; amounts stay decimal strings (no float arithmetic), and response shapes are validated | `frontend/src/lib/apiClient.ts` | `transactionsApi.test.ts`, `TransactionsPanel.test.tsx` |

## Test-only credential

`TEST_ADMIN_DATABASE_URL` (the local bootstrap superuser) is read **only** by
the integration tests. It is the only way to prove that NOLOGIN roles have no
password, because `pg_authid` is superuser-only. The application never reads it.

## Not yet implemented

Data deletion pipeline and the route that sets `deletion_requested_at`
(Milestone 11; it must also remove accounts, categories, snapshots,
transactions, transfers and decisions, which no application role can delete
today, and must run transfer deletions inside the owner's RLS context because
the deferred validator fails closed without it); rate limiting; security headers at the hosting edge (M12).
Browser sign-in against a real Supabase project has not been exercised
(no project credentials in this environment). *Privacy requirements pending transcription from frozen v1.3.*
