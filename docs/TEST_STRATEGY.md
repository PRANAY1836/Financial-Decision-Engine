# Test Strategy

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Principles

- Integration tests run against **real PostgreSQL 16** bootstrapped by
  `infra/postgres/init-roles.sh`, never SQLite (Architecture v1.3 foundation invariant).
- Pytest runs with warnings treated as errors and strict markers.
- Integration tests need `DATABASE_URL`, `DIRECT_DATABASE_URL`,
  `WORKER_DATABASE_URL`, `OPERATOR_DATABASE_URL` and
  `TEST_ADMIN_DATABASE_URL` (environment or root `.env`). When any is
  missing they **fail** rather than skip. To run unit tests alone, use
  `uv run pytest -m "not integration"`.

## Suites

| Suite | Location | Covers |
|-------|----------|--------|
| Backend unit | `backend/tests/unit` | Config validation (missing vars, wildcard and malformed CORS, non-Postgres URLs, Supabase URL rules and derived JWKS/issuer), error envelope (404/405/422/500/AppError), request id, CORS behaviour, log redaction. **M2:** `test_auth.py` (ephemeral RS256 and ES256 keys, fake JWKS endpoint and a loopback HTTP JWKS server; valid tokens; 19 rejected token kinds × GET/PATCH with no token leakage; malformed headers; JWKS outage 503; cache hit, TTL, forced refresh on unknown `kid`, rate limit, concurrent coalescing, back-off) and `test_profile_schema.py` (`PATCH` body validation, two-decimal money serialisation) |
| Backend integration | `backend/tests/integration` | Health 200/503 (unreachable port, wrong password), LOGIN role authentication × 4, NOLOGIN roles × 5, bootstrap invariants (including non-inheriting `fde_rls_user` membership and `SET LOCAL ROLE`), Alembic upgrade → downgrade `0002` → upgrade → downgrade `0001` → upgrade → downgrade base → upgrade (M3: with catalog assertions at each step), Alembic refusing a non-migrator role. **M2:** `test_user_profiles_rls.py` (columns and defaults, constraints with no FK, RLS enabled and forced, the exact policy, grants, no effective privilege for other roles, `fde_api_role` denied without `SET LOCAL ROLE`, fail-closed when unset, empty or garbage, cross-user isolation, no `DELETE`, context ends with the transaction, owner subject to forced RLS) and `test_me_api.py` (RS256/ES256 `GET /me` auto-provisions once, `PATCH` persists exact decimals including `999999999999.99`, `PATCH` first call provisions, 422 cases change nothing, 403 lockout on GET and PATCH, single-connection pool isolation A → B → A → 422 → B) |
| Backend unit (M3) | `backend/tests/unit/test_snapshot_rules.py`, `test_m3_schemas.py` | Boundary normalisation per mode (Asia/Kolkata, UTC, DST zones: END_OF_DAY = next local midnight − 1 µs), AS_OF date mismatch, future guard at the 5 s edge, anchor tie-breaking (same instant → higher `cutoff_rank`; then `created_at`, `id`), freshness thresholds (7d − 1 µs → FRESH, 7d → WARNING, 29d23h → WARNING, 30d → CRITICAL, none → MISSING); money parsing and serialisation (floats, booleans, exponents, `NaN`, 3 decimals and overflow rejected; `-0.00` → `0.00`), snapshot, account and category body validation, UTC timestamp rendering |
| Backend integration (M3) | `test_m3_schema_rls.py`, `test_accounts_api.py`, `test_categories_api.py` | Exact columns, constraints and indexes from the catalog; RLS forced and policies; per-role privileges; isolation; composite FK (23503); trigger via direct SQL (`now() + interval '1 minute'` → `FDE01`, `now() + 2 s` accepted, UPDATE path); API CRUD, 409 conflicts, archive/unarchive, IDOR → 404, malformed ids → 404, profile-timezone default, AS_OF and mismatch, service and trigger future rejections → 422, archived account → 409, tie-breaking on one Asia/Kolkata date, tolerance snapshot not yet the anchor, freshness at real DB timestamps, starter seeding (once, concurrently, not re-created after archiving), lockout on all 9 routes, 401 |
| Frontend | `frontend/src/**/*.test.ts(x)` | Shell title and tagline; loading, healthy, 503 envelope and network error states; `formatINR`; API client. **M2:** Bearer token attached to `/me` (never to `/health`), 401 and 403 `ACCOUNT_DELETION_IN_PROGRESS` surfaced, sign-in, sign-up and error UI, profile load and save (only changed fields, money as strings), client-side validation, lockout and expired-session states, unconfigured, signed-out and signed-in app shell. **M3:** `resourcesApi.test.ts` (accounts, snapshots and categories client: URLs, Bearer, bodies, `SNAPSHOT_BOUNDARY_IN_FUTURE` as `ApiError`, shape guards), `snapshotForm.test.ts` (payload per boundary mode, AS_OF instant and timezone, validation), `AccountsPanel.test.tsx` (formatted INR including negatives, the four freshness badges, create, name conflict, record snapshot, `SNAPSHOT_BOUNDARY_IN_FUTURE` alert, archive, show archived, lockout), `CategoriesPanel.test.tsx` (Expense/Income grouping, starter tag, add, archive/unarchive, conflict, 401), and App tabs |
| Bootstrap drift | `backend/tests/integration/test_bootstrap_drift.py` | Alters `fde_api_role`, `fde_deletion_worker`, `fde_deletion_operator` and the `fde_rls_user` membership to `INHERIT`, re-runs `infra/postgres/init-roles.sh` (needs `bash` and `psql` on PATH), and asserts `NOINHERIT` and `INHERIT FALSE, SET TRUE` are restored |
| CI-only | `.github/workflows/ci.yml` | `init-roles.sh` fails closed when a password is missing; idempotent re-run; Alembic CLI round trip (`0002` → head → `0001` → head → base → head) |

## Acceptance tests AT-01 to AT-54

Defined in frozen v1.3. **All NOT RUN**: they belong to Milestones 2–12.
Milestones 1–3 verify only the bootstrap, role, authentication, RLS, profile,
account, category and snapshot checks listed above. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for the latest
recorded run.
