# Data Model

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Current state (Milestone 3)

- Schema `app`, owned by `fde_migrator`, holds five tables, all owned by
  `fde_migrator`: `app.alembic_version` (Alembic), `app.user_profiles`
  (revision `0002_user_profiles_and_rls`), and `app.accounts`,
  `app.categories` and `app.balance_snapshots` (revision
  `0003_accounts_categories_snapshots`).
- Schema `public` holds no relations.
- No transaction, transfer, budget, recurrence or deletion tables exist yet
  (Milestone 4+).
- Revision `0003` widens `app.alembic_version.version_num` from Alembic's
  default `varchar(32)` to `varchar(64)`, because its id is 34 characters long.
  The widening is conditional (skipped when already wide) and is kept on
  downgrade.

## Roles and privileges

Every role below is `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`
(set and verified by `infra/postgres/init-roles.sh`).

| Role | LOGIN | Role-level inheritance (`rolinherit`) | `USAGE` on `app` | `CREATE` on `app` | Notes |
|------|-------|----------------------------|----------------|-----------------|-------|
| `fde_migrator` | yes | `INHERIT` | owner | owner | Alembic only |
| `fde_api_role` | yes | **`NOINHERIT`** | **no** (only after `SET LOCAL ROLE fde_rls_user`) | no | Runtime pool; member of `fde_rls_user` `WITH INHERIT FALSE, SET TRUE` |
| `fde_deletion_worker` | yes | **`NOINHERIT`** | yes | no | No table privileges |
| `fde_deletion_operator` | yes | **`NOINHERIT`** | yes | no | No table privileges |
| `fde_rls_user` | no | `INHERIT` (PostgreSQL default, not changed) | yes | no | No password |
| `fde_deletion_executor` | no | `INHERIT` (default, not changed) | yes | no | No password |
| `fde_integrity_validator` | no | `INHERIT` (default, not changed) | yes | no | No password |
| `anon`, `authenticated` | no | `INHERIT` (default, not changed) | **revoked** | no | Supabase parity; no password |
| `PUBLIC` | n/a | n/a | **revoked** | no | |

### Role-level `NOINHERIT` on the runtime LOGIN roles

`fde_api_role`, `fde_deletion_worker` and `fde_deletion_operator`:

- are created `NOINHERIT`;
- are converged back to `NOINHERIT` on every bootstrap run;
- are checked fail-closed by bootstrap (`rolinherit` must be `false`).

So even a future membership granted without explicit options cannot hand
these roles privileges implicitly: any role switch has to be an explicit
`SET (LOCAL) ROLE`. `fde_migrator` stays `INHERIT`.

These integration tests cover it:

- `test_runtime_login_roles_are_noinherit` checks `rolinherit = false`.
- `test_rerun_converges_inherit_drift_to_noinherit` alters the three roles
  (and the `fde_rls_user` membership) to `INHERIT`, re-runs `init-roles.sh`,
  and asserts that `NOINHERIT` and `INHERIT FALSE, SET TRUE` are restored.

### `fde_api_role` → `fde_rls_user` (fail-closed, non-inheriting)

Bootstrap grants `GRANT fde_rls_user TO fde_api_role WITH INHERIT FALSE, SET TRUE`
(PostgreSQL 16 per-grant options):

- `INHERIT FALSE`: `fde_api_role` does **not** automatically hold any
  privilege of `fde_rls_user`. Without a role switch it has no `USAGE` on `app`.
- `SET TRUE`: a request may switch with `SET LOCAL ROLE fde_rls_user`. The
  switch ends when the transaction ends (since Milestone 2 the API does this for every
  authenticated request; see "Per-transaction RLS binding" below,
  [ADR-0007](decisions/ADR-0007.md)).

`init-roles.sh` verifies these options fail-closed. The integration tests
`test_api_role_membership_in_rls_user_is_set_only` and
`test_api_role_does_not_inherit_rls_user_without_set_local_role` (which also
proves that an explicit `SET LOCAL ROLE fde_rls_user` still succeeds inside a
transaction) assert them.

## `app.user_profiles` (Milestone 2, revision `0002_user_profiles_and_rls`)

One row per Supabase Auth user. Created idempotently on the first
authenticated API call (`INSERT ... ON CONFLICT (user_id) DO NOTHING`, then
`SELECT`).

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `user_id` | `uuid` | no | | `pk_user_profiles`. Supabase `sub`. **Intentionally no FK to `auth.users`** (ADR-0007) |
| `display_name` | `varchar(120)` | yes | | |
| `timezone` | `varchar(64)` | no | `'Asia/Kolkata'` | API accepts IANA names only |
| `currency_code` | `char(3)` | no | `'INR'` | `ck_user_profiles_currency_code_inr`: `= 'INR'` |
| `safety_buffer_inr` | `numeric(14,2)` | no | `0.00` | `ck_user_profiles_safety_buffer_inr_non_negative`: `>= 0` |
| `default_horizon_days` | `integer` | no | `30` | `ck_user_profiles_default_horizon_days_range`: `BETWEEN 1 AND 365` |
| `default_income_certainty` | `varchar(20)` | no | `'CONFIRMED_ONLY'` | `ck_user_profiles_default_income_certainty`: `CONFIRMED_ONLY` or `INCLUDE_ESTIMATED` |
| `deletion_requested_at` | `timestamptz` | yes | | Non-null locks the account (403 `ACCOUNT_DELETION_IN_PROGRESS`) |
| `created_at` | `timestamptz` | no | `now()` | |
| `updated_at` | `timestamptz` | no | `now()` | Set to `now()` by every `PATCH /api/v1/me` |

### Privileges

- `REVOKE ALL ON app.user_profiles FROM PUBLIC, anon, authenticated`.
- `GRANT SELECT, INSERT, UPDATE ON app.user_profiles TO fde_rls_user`.
  There is **no `DELETE`** for any application role.
- `fde_api_role`, `fde_deletion_worker`, `fde_deletion_operator`,
  `fde_deletion_executor` and `fde_integrity_validator` have **no** direct
  or effective privilege on the table.

### Row-level security (fail-closed)

- `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
- One policy, `user_profiles_owner_isolation`, `FOR ALL TO fde_rls_user`,
  with the same `USING` and `WITH CHECK` predicate:
  `user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid`.
- When `app.current_user_id` is unset or `''`, the predicate is `NULL`:
  `SELECT` returns 0 rows, `UPDATE` changes 0 rows, `INSERT` is rejected
  (`42501`). A value that is not a UUID raises `22P02`.
- `FORCE` also applies to the owner. `fde_migrator` has no policy, so it
  sees 0 rows and cannot change any row. Out-of-band changes (for example
  setting `deletion_requested_at` in tests) need a role that bypasses RLS.
  Today that is only the test-only bootstrap superuser. The deletion pipeline
  (Milestone 11) is expected to supply its own path.

### Per-transaction RLS binding

Every authenticated request runs in one transaction on the `fde_api_role`
pool (`app/api/deps.py`, `app/db/rls.py`). Before any application query, it runs:

```sql
SET LOCAL ROLE fde_rls_user;
SELECT set_config('app.current_user_id', :uid, true);
```

Both settings are transaction-scoped and end with `COMMIT`/`ROLLBACK`.
Connection-level `SET ROLE` and `set_config(..., false)` are never used.
`test_pooled_connection_never_leaks_role_or_user_between_requests` proves
this on a single pooled connection.

## Milestone 3 tables (revision `0003_accounts_categories_snapshots`)

All three tables follow the `app.user_profiles` pattern:

- `REVOKE ALL ... FROM PUBLIC, anon, authenticated`.
- `ENABLE` + `FORCE ROW LEVEL SECURITY`.
- One policy `<table>_owner_isolation`, `AS PERMISSIVE FOR ALL TO fde_rls_user`,
  with `USING` and `WITH CHECK` both
  `user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid`.
- `UNIQUE (user_id, id)` on every table: the target of tenant-safe composite
  foreign keys ([ADR-0007](decisions/ADR-0007.md)).

| Table | `fde_rls_user` privileges | Why |
|-------|---------------------------|-----|
| `app.accounts` | `SELECT, INSERT, UPDATE` | Accounts are archived, never deleted |
| `app.categories` | `SELECT, INSERT, UPDATE` | Categories are archived, never deleted |
| `app.balance_snapshots` | `SELECT, INSERT` | Append-only, immutable snapshot history |

No application role has `DELETE` on any of them. No other role has any privilege on them.

### `app.accounts`

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `id` | `uuid` | no | `gen_random_uuid()` | `pk_accounts` |
| `user_id` | `uuid` | no | | `fk_accounts_user_id_user_profiles` → `app.user_profiles(user_id)`; `uq_accounts_user_id_id UNIQUE (user_id, id)` |
| `name` | `varchar(100)` | no | | `ux_accounts_user_id_active_name`: unique `(user_id, lower(name)) WHERE NOT is_archived` |
| `account_type` | `varchar(20)` | no | | `ck_accounts_account_type`: `BANK_SAVINGS`, `BANK_CURRENT`, `CASH`, `WALLET` |
| `currency_code` | `char(3)` | no | `'INR'` | `ck_accounts_currency_code_inr` (INR only, no multi-currency) |
| `is_archived` | `boolean` | no | `false` | |
| `created_at`, `updated_at` | `timestamptz` | no | `now()` | `updated_at` set by every PATCH |

### `app.categories`

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `id` | `uuid` | no | `gen_random_uuid()` | `pk_categories` |
| `user_id` | `uuid` | no | | `fk_categories_user_id_user_profiles`; `uq_categories_user_id_id UNIQUE (user_id, id)` |
| `name` | `varchar(80)` | no | | `ux_categories_user_id_kind_active_name`: unique `(user_id, kind, lower(name)) WHERE NOT is_archived` |
| `kind` | `varchar(20)` | no | | `ck_categories_kind`: `EXPENSE` or `INCOME` |
| `is_system` | `boolean` | no | `false` | `true` for the seeded starter set |
| `is_archived` | `boolean` | no | `false` | |
| `created_at`, `updated_at` | `timestamptz` | no | `now()` | |

**Starter categories:**

- **Seeding:** `GET /api/v1/categories` seeds them while the user has no
  system category at all (archived starters count, so archiving one never
  brings it back). It uses a partial-index UPSERT
  (`ON CONFLICT (user_id, kind, lower(name)) WHERE NOT is_archived DO NOTHING`),
  so concurrent first requests seed exactly
  once, and an active custom category with the same kind and name is kept.
- **Expense:** Rent & Housing, Groceries, Dining & Food Delivery,
  Transport & Fuel, Utilities & Bills, Subscriptions, Healthcare, Shopping,
  Education, Miscellaneous.
- **Income:** Salary, Freelance / Side Income, Interest & Refunds, Other Income.

### `app.balance_snapshots` ([ADR-0001](decisions/ADR-0001.md), [ADR-0005](decisions/ADR-0005.md))

| Column | Type | Null | Default | Constraint |
|--------|------|------|---------|------------|
| `id` | `uuid` | no | `gen_random_uuid()` | `pk_balance_snapshots` |
| `user_id` | `uuid` | no | | `uq_balance_snapshots_user_id_id UNIQUE (user_id, id)` |
| `account_id` | `uuid` | no | | `fk_balance_snapshots_user_id_account_id_accounts FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id)`; `uq_balance_snapshots_user_id_account_id_id UNIQUE (user_id, account_id, id)` (target for Milestone 4 account-aware FKs) |
| `balance_inr` | `numeric(14,2)` | no | | Signed (an overdrawn current account can be negative) |
| `balance_basis` | `varchar(20)` | no | `'AVAILABLE'` | `AVAILABLE` or `LEDGER` |
| `boundary_mode` | `varchar(20)` | no | | `START_OF_DAY`, `AS_OF_TIMESTAMP`, `END_OF_DAY` |
| `cutoff_rank` | `smallint` | no | | `IN (1,2,3)`, and coupled exactly to the mode: START=1, AS_OF=2, END=3 |
| `snapshot_date` | `date` | no | | Local calendar date in `snapshot_timezone` |
| `snapshot_time_at` | `timestamptz` | yes | | Required for `AS_OF_TIMESTAMP`, `NULL` otherwise (`ck_..._snapshot_time_at_presence`) |
| `snapshot_timezone` | `varchar(64)` | no | | IANA timezone at write time (API default: the profile timezone) |
| `normalized_effective_at` | `timestamptz` | no | | Derived; for `AS_OF_TIMESTAMP` it must equal `snapshot_time_at` (`ck_..._as_of_effective_at`) |
| `note` | `varchar(280)` | yes | | |
| `created_at` | `timestamptz` | no | `now()` | |

The table has exactly one foreign key, and it is composite. A snapshot can
only reference an account of the same `user_id`; this holds even for the
superuser.

**Anchor index:** `ix_balance_snapshots_anchor (user_id, account_id,
normalized_effective_at DESC, cutoff_rank DESC, created_at DESC, id DESC)`.

**Boundary normalisation** (`app/services/snapshots.py`):

| Mode | `cutoff_rank` | `normalized_effective_at` |
|------|---------------|---------------------------|
| `START_OF_DAY` | 1 | Local `00:00:00` of `snapshot_date` in `snapshot_timezone` |
| `AS_OF_TIMESTAMP` | 2 | Exactly `snapshot_time_at`. Its local date in `snapshot_timezone` must equal `snapshot_date`, otherwise 422 `SNAPSHOT_DATE_MISMATCH` |
| `END_OF_DAY` | 3 | Local `23:59:59.999999`. Computed as the start of the next local day minus 1 µs, so DST days of 23 or 25 hours are exact |

**Write-time future-boundary guard:**

- The `BEFORE INSERT OR UPDATE` trigger `balance_snapshots_reject_future_boundary`
  runs `app.trg_reject_future_snapshot_boundary()`. That function is owned by
  `fde_migrator`, uses `SET search_path = ''`, is `SECURITY INVOKER`, and has
  `EXECUTE` revoked from `PUBLIC`.
- It raises SQLSTATE `FDE01` (`SNAPSHOT_BOUNDARY_IN_FUTURE`) when
  `normalized_effective_at > clock_timestamp() + interval '5 seconds'`.
- The service applies the same rule first. Both paths surface as
  422 `SNAPSHOT_BOUNDARY_IN_FUTURE`.

**Anchor:** the latest snapshot with `normalized_effective_at <= as_of`,
ordered by `(normalized_effective_at, cutoff_rank, created_at, id)`
descending. On the same local date this means `END_OF_DAY` beats a mid-day
`AS_OF_TIMESTAMP`, which beats `START_OF_DAY`. At an identical instant, the
higher `cutoff_rank` wins.

**Freshness** of the anchor (ADR-0005), with age = `as_of - normalized_effective_at`:

| Age | Status |
|-----|--------|
| `< 7 days` | `FRESH` |
| `>= 7` and `< 30 days` | `WARNING` |
| `>= 30 days` | `CRITICAL` |
| No anchor | `MISSING` |

`snapshot_age_days` is the age in whole days, rounded down.

## Planned entities (later milestones)

`transactions`, `transfers`, `snapshot_transaction_decisions`, budgets,
recurring rules and others: *pending transcription from frozen v1.3*. All
will live in schema `app` (`Base.metadata` is pinned to `schema="app"` with a
fixed naming convention).
