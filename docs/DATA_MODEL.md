# Data Model

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Current state (Milestone 8)

- Schema `app`, owned by `fde_migrator`, holds sixteen tables, all owned by
  `fde_migrator`:
  - `app.alembic_version` (Alembic);
  - `app.user_profiles` (revision `0002_user_profiles_and_rls`);
  - `app.accounts`, `app.categories` and `app.balance_snapshots` (revision
    `0003_accounts_categories_snapshots`);
  - `app.transfers`, `app.transactions` and `app.snapshot_transaction_decisions`
    (revision `0004_transactions_transfers_decisions`);
  - `app.budgets`, `app.recurring_rules` and `app.scheduled_occurrences`
    (revision `0005_budgets_recurring_occurrences`);
  - `app.savings_goals`, `app.planned_savings_allocations`,
    `app.csv_import_batches` and `app.csv_import_rows` (revision
    `0006_savings_goals_and_csv_import`), which also adds
    `app.transactions.import_batch_id`;
  - `app.purchase_scenarios` (revision `0007_purchase_scenarios`, Milestone 8;
    Milestone 7 added no table).
- Two functions: `app.trg_reject_future_snapshot_boundary()` (owned by
  `fde_migrator`, M3) and `app.trg_verify_transfer_balance()` (owned by
  **`fde_integrity_validator`**, M4). Milestones 5 to 8 add none.
- Schema `public` holds no relations.
- Milestone 10 adds `app.idempotency_keys` and `app.audit_events`; Milestone 11
  adds `app.account_deletion_requests` (table 18 of 18) and the four
  `fde_deletion_executor`-owned deletion routines (see the Milestone 11
  section below). Alerts (Milestone 9) are computed on read and have no table.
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
| `fde_deletion_worker` | yes | **`NOINHERIT`** | yes | no | No table privileges. **M11:** `EXECUTE` on `app.claim_deletion_job`, `app.record_auth_deletion_result` and `app.execute_user_purge` only |
| `fde_deletion_operator` | yes | **`NOINHERIT`** | yes | no | No table privileges. **M11:** `EXECUTE` on `app.requeue_failed_deletion` only |
| `fde_rls_user` | no | `INHERIT` (PostgreSQL default, not changed) | yes | no | No password |
| `fde_deletion_executor` | no | `INHERIT` (default, not changed) | yes | no (only inside revision `0009`, revoked by the wrapper) | No password, no members. **M11:** owns the four deletion routines; `SELECT, UPDATE` on `app.account_deletion_requests` and `SELECT, DELETE` on the 17 user-owned tables, each through its own RLS policy |
| `fde_integrity_validator` | no | `INHERIT` (default, not changed) | yes | no (only inside revision `0004`, revoked before it commits) | No password. **M4:** owns `app.trg_verify_transfer_balance()`; `SELECT` on `app.transfers` and `app.transactions` only, through its own RLS SELECT policies |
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
- `fde_api_role`, `fde_deletion_worker`, `fde_deletion_operator` and
  `fde_integrity_validator` have **no** direct or effective privilege on the
  table. Since Milestone 11, `fde_deletion_executor` has `SELECT, DELETE`
  (only for the account being purged; see the Milestone 11 section).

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
  Outside tests that is only the deletion pipeline (Milestone 11), whose
  `SECURITY DEFINER` routines act in the owner's context.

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

## Milestone 4 tables (revision `0004_transactions_transfers_decisions`)

All three tables follow the Milestone 3 pattern: `REVOKE ALL` from
`PUBLIC`/`anon`/`authenticated`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, one
`<table>_owner_isolation` policy (`AS PERMISSIVE FOR ALL TO fde_rls_user`,
`USING` and `WITH CHECK` both the fail-closed `app.current_user_id` predicate),
and `UNIQUE (user_id, id)`.

| Table | `fde_rls_user` privileges | `fde_integrity_validator` | Why |
|-------|---------------------------|---------------------------|-----|
| `app.transfers` | `SELECT, INSERT, UPDATE` | `SELECT` + `transfers_integrity_validator_read` | Voided, never deleted ([ADR-0009](decisions/ADR-0009.md)) |
| `app.transactions` | `SELECT, INSERT, UPDATE` | `SELECT` + `transactions_integrity_validator_read` | Voided, never deleted |
| `app.snapshot_transaction_decisions` | `SELECT, INSERT, UPDATE` | none | A decision is replaced, never deleted |

**No role has `DELETE`** on any of them. The validator's policies are
`AS PERMISSIVE FOR SELECT TO fde_integrity_validator USING (<same predicate>)`,
so even the validator sees only the current user's rows.

### `app.transfers`

| Column | Type | Rule |
|--------|------|------|
| `id` | `uuid` | PK, `gen_random_uuid()` |
| `user_id` | `uuid` | FK → `user_profiles (user_id)` |
| `from_account_id`, `to_account_id` | `uuid` | Composite FKs `(user_id, *_account_id) → accounts (user_id, id)`; `CHECK (from_account_id <> to_account_id)` |
| `amount_inr` | `numeric(14,2)` | `CHECK (amount_inr > 0)` |
| `transfer_date` | `date` | |
| `transfer_time_at` | `timestamptz` | nullable |
| `note` | `varchar(280)` | nullable |
| `status` | `varchar(20)` | `POSTED` (default) or `VOIDED` |
| `voided_at` | `timestamptz` | set exactly when `status = 'VOIDED'` (CHECK) |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

Index `ix_transfers_user_id_transfer_date (user_id, transfer_date DESC, created_at DESC, id DESC)`.

### `app.transactions`

| Column | Type | Rule |
|--------|------|------|
| `id` | `uuid` | PK |
| `user_id` | `uuid` | NOT NULL; shared by every composite FK |
| `account_id` | `uuid` | `(user_id, account_id) → accounts (user_id, id)` |
| `category_id` | `uuid` | nullable; `(user_id, category_id) → categories (user_id, id) ON DELETE SET NULL (category_id)` |
| `transfer_id` | `uuid` | nullable; `(user_id, transfer_id) → transfers (user_id, id)` |
| `txn_type` | `varchar(20)` | `EXPENSE`, `INCOME`, `REFUND`, `TRANSFER_OUT`, `TRANSFER_IN` |
| `direction` | `varchar(10)` | `DEBIT` for `EXPENSE`/`TRANSFER_OUT`; `CREDIT` for `INCOME`/`REFUND`/`TRANSFER_IN` (CHECK) |
| `amount_inr` | `numeric(14,2)` | `CHECK (amount_inr > 0)`; the sign is carried by `direction` |
| `txn_date` | `date` | |
| `txn_time_at` | `timestamptz` | nullable |
| `merchant_or_title` | `varchar(160)` | |
| `note` | `varchar(280)` | nullable |
| `status` | `varchar(20)` | `POSTED` (default), `PENDING` or `VOIDED`; transfer legs only `POSTED`/`VOIDED` |
| `voided_at` | `timestamptz` | set exactly when `status = 'VOIDED'` |
| `void_reason` | `varchar(200)` | only when voided |
| `import_batch_id` | `uuid` | nullable (Milestone 6); `(user_id, import_batch_id) → csv_import_batches (user_id, id) ON DELETE SET NULL (import_batch_id)`; set only on transactions created by a CSV import commit |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

- `ck_transactions_transfer_link`: transfer types need `transfer_id` and no
  category; other types must have no `transfer_id`.
- `UNIQUE (user_id, account_id, id)`: the target of the decision FK.
- **PostgreSQL 15+ column-list FK action** `ON DELETE SET NULL (category_id)`:
  deleting a category clears only `category_id`. Without the column list,
  `SET NULL` would also try to null `user_id` (NOT NULL, shared by the other
  composite FKs) and fail. Catalog: `pg_constraint.confdeltype = 'n'`,
  `confdelsetcols` = `{category_id}`. No application role can delete a
  category today; this protects the future deletion pipeline.
- Partial unique index `ux_transactions_user_id_transfer_id_txn_type
  (user_id, transfer_id, txn_type) WHERE transfer_id IS NOT NULL`: at most one
  `TRANSFER_OUT` and one `TRANSFER_IN` per transfer.
- Query index `ix_transactions_user_id_account_id_txn_date
  (user_id, account_id, txn_date DESC, created_at DESC, id DESC)`.

### `app.snapshot_transaction_decisions` ([ADR-0001](decisions/ADR-0001.md))

| Column | Type | Rule |
|--------|------|------|
| `id` | `uuid` | PK |
| `user_id`, `account_id` | `uuid` | |
| `snapshot_id` | `uuid` | `(user_id, account_id, snapshot_id) → balance_snapshots (user_id, account_id, id)` |
| `transaction_id` | `uuid` | `(user_id, account_id, transaction_id) → transactions (user_id, account_id, id)` |
| `decision` | `varchar(30)` | `INCLUDED_IN_SNAPSHOT` or `EXCLUDED_FROM_SNAPSHOT` |
| `reason` | `varchar(200)` | nullable |
| `created_at`, `updated_at` | `timestamptz` | |

`UNIQUE (user_id, snapshot_id, transaction_id)`: one decision per pair (the
API upserts). Both FKs include `account_id`, so a decision can never pair a
snapshot on account A with a transaction on account B, whichever
`account_id` the row claims (23503).

### Deferred transfer validator ([ADR-0006](decisions/ADR-0006.md))

`app.trg_verify_transfer_balance()` is `plpgsql`, `SECURITY DEFINER`,
`SET search_path = ''`, owned by `fde_integrity_validator`, with `EXECUTE`
held by its owner only (no `PUBLIC`, no migrator, no runtime role). It is
attached as two constraint triggers:

```sql
CREATE CONSTRAINT TRIGGER transfers_verify_transfer_balance
    AFTER INSERT OR UPDATE OR DELETE ON app.transfers
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION app.trg_verify_transfer_balance();
-- and transactions_verify_transfer_balance on app.transactions
```

At COMMIT, for every transfer touched by the transaction, it checks:

- there are exactly two legs;
- one is `TRANSFER_OUT` / `DEBIT` on `from_account_id`;
- one is `TRANSFER_IN` / `CREDIT` on `to_account_id`;
- both match the header's `amount_inr`, `transfer_date` and `status`.

Anything else raises SQLSTATE **`FDE02`** with message
`TRANSFER_INTEGRITY_VIOLATION`, and the whole transaction rolls back. Examples:
a header without legs, one leg only, a mismatched amount, date or account,
voiding one leg, voiding only the header, or changing only the header amount.
A standalone transaction (`transfer_id IS NULL`) is not checked.

**Fail-closed context:** the function reads the rows through RLS as the
validator, so it can only see the owner's rows. It raises `FDE02` when
`app.current_user_id` is unset or belongs to another user. Transfer data can
therefore be changed only inside the owner's RLS transaction, even by the
bootstrap superuser.

### Provisioning (v1.3.1 Section 1.2: migration-time role switch)

`infra/postgres/run-migrations.sh` wraps every Alembic command:

1. **Pre-migration** (bootstrap superuser):
   `GRANT fde_integrity_validator TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE`.
   `fde_migrator` gains none of the validator's privileges; it can only
   `SET ROLE` to it.
2. **Migration**: `alembic <args>` as `fde_migrator` (`DIRECT_DATABASE_URL`).
   Inside revision `0004`'s transaction:
   1. `GRANT CREATE ON SCHEMA app TO fde_integrity_validator`.
   2. `SET LOCAL ROLE fde_integrity_validator`: create the function.
      `REVOKE ALL ON FUNCTION ... FROM PUBLIC`, plus a temporary
      `GRANT EXECUTE ... TO fde_migrator` (PostgreSQL checks `EXECUTE` at
      `CREATE TRIGGER` time). `RESET ROLE`.
   3. `REVOKE CREATE ON SCHEMA app FROM fde_integrity_validator`.
   4. Validator `SELECT` grants and policies; the two constraint triggers.
   5. `SET LOCAL ROLE fde_integrity_validator`:
      `REVOKE EXECUTE ... FROM fde_migrator`. `RESET ROLE`.
   6. A fail-closed `DO` block re-checks the owner, `SECURITY DEFINER`, the
      empty `search_path`, `EXECUTE` grantees and the absence of `CREATE`.
3. **Post-migration** (bootstrap superuser; always, from an `EXIT` trap, even
   after a failure): revoke every membership, then fail closed unless the
   catalog shows zero `fde_migrator` memberships in `fde_integrity_validator`,
   no `CREATE` on `app` for the validator, and (if the function exists) the
   owner, `SECURITY DEFINER`, `search_path=""` and owner-only `EXECUTE`.

`downgrade()` drops the triggers, policies and tables, then the function as
its owner (`SET LOCAL ROLE fde_integrity_validator`). So downgrades go through
the wrapper too.

## Milestone 5 tables (revision `0005_budgets_recurring_occurrences`)

All three tables follow the Milestone 3/4 pattern: `REVOKE ALL` from
`PUBLIC`/`anon`/`authenticated`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, one
`<table>_owner_isolation` policy (`AS PERMISSIVE FOR ALL TO fde_rls_user`,
`USING` and `WITH CHECK` both the fail-closed `app.current_user_id` predicate),
`UNIQUE (user_id, id)` and tenant-safe composite FKs `(user_id, <ref>_id)`.
The revision creates no function or trigger and needs no role switch, but it
still runs only through `infra/postgres/run-migrations.sh`.

| Table | `fde_rls_user` privileges | Why |
|-------|---------------------------|-----|
| `app.budgets` | `SELECT, INSERT, UPDATE, DELETE` | A monthly limit is a setting; removing it is allowed (the only `DELETE` grant in the schema) |
| `app.recurring_rules` | `SELECT, INSERT, UPDATE` | Deactivated (`is_active = false`), never deleted |
| `app.scheduled_occurrences` | `SELECT, INSERT, UPDATE` | Skipped or settled, never deleted ([ADR-0009](decisions/ADR-0009.md)) |

No other role (validator, deletion roles, `fde_api_role` without
`SET LOCAL ROLE`) has any privilege on them.

### `app.budgets`

| Column | Type | Rule |
|--------|------|------|
| `id` | `uuid` | PK, `gen_random_uuid()` |
| `user_id` | `uuid` | FK → `user_profiles (user_id)` |
| `category_id` | `uuid` | Composite FK `(user_id, category_id) → categories (user_id, id)` (no action: a category with budgets cannot be deleted) |
| `month_start` | `date` | `CHECK (EXTRACT(DAY FROM month_start) = 1)` |
| `limit_inr` | `numeric(14,2)` | `CHECK (limit_inr > 0)` |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

`UNIQUE (user_id, category_id, month_start)`: one limit per category and
month (the API upserts on it). The API also requires an active `EXPENSE`
category; the database does not (a category's kind is not in the FK).

### `app.recurring_rules` ([ADR-0004](decisions/ADR-0004.md), [ADR-0005](decisions/ADR-0005.md))

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | as above |
| `account_id` | `uuid` | Composite FK → `accounts` |
| `category_id` | `uuid` | nullable; composite FK → `categories` **`ON DELETE SET NULL (category_id)`** |
| `title` | `varchar(160)` | |
| `rule_type` | `varchar(20)` | `EXPENSE` or `INCOME` |
| `amount_inr` | `numeric(14,2)` | `> 0` |
| `certainty` | `varchar(20)` | `INCOME` → `CONFIRMED` or `ESTIMATED` (required); `EXPENSE` → NULL |
| `cadence` | `varchar(20)` | `WEEKLY`, `BIWEEKLY`, `MONTHLY`, `QUARTERLY`, `YEARLY` |
| `anchor_date` | `date` | first occurrence |
| `end_date` | `date` | nullable; `>= anchor_date` |
| `is_active` | `boolean` | default `true` |
| `note` | `varchar(280)` | nullable |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

### `app.scheduled_occurrences` ([ADR-0009](decisions/ADR-0009.md))

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | as above |
| `rule_id` | `uuid` | nullable (NULL = one-off); composite FK → `recurring_rules` **`ON DELETE SET NULL (rule_id)`** |
| `account_id` | `uuid` | Composite FK → `accounts` |
| `category_id` | `uuid` | nullable; composite FK → `categories` **`ON DELETE SET NULL (category_id)`** |
| `title` | `varchar(160)` | |
| `occurrence_type` | `varchar(20)` | `EXPENSE` or `INCOME` |
| `expected_date` | `date` | |
| `expected_amount_inr` | `numeric(14,2)` | `> 0` |
| `certainty` | `varchar(20)` | same rule as on recurring rules |
| `status` | `varchar(30)` | `PENDING` (default), `SKIPPED`, `SETTLED_WITH_TXN`, `SETTLED_MANUAL_NO_TXN` |
| `matched_transaction_id` | `uuid` | nullable; composite FK → `transactions` **`ON DELETE SET NULL (matched_transaction_id)`** |
| `settled_date` | `date` | |
| `settled_amount_inr` | `numeric(14,2)` | `> 0` when set |
| `settlement_timezone` | `varchar(64)` | IANA name captured by the server (profile timezone) |
| `settled_at` | `timestamptz` | |
| `settlement_note` | `varchar(280)` | allowed in every status (skip reason, manual note) |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

`ck_scheduled_occurrences_status_fields` couples the settlement columns to
`status`:

| `status` | `matched_transaction_id` | `settled_date`, `settled_amount_inr` (> 0), `settled_at` | `settlement_timezone` |
|----------|--------------------------|-----------------------------------------------------------|-----------------------|
| `PENDING`, `SKIPPED` | NULL | NULL | NULL |
| `SETTLED_WITH_TXN` | NOT NULL | NOT NULL | not constrained |
| `SETTLED_MANUAL_NO_TXN` | NULL | NOT NULL | NOT NULL |

Because of this coupling, deleting a transaction that settles an occurrence
is rejected (the `SET NULL` action would leave a `SETTLED_WITH_TXN` row with
no transaction, which fails the CHECK). No role can delete transactions
anyway; the case is pinned by a test.

Indexes:

- `ux_scheduled_occurrences_user_id_rule_id_expected_date` — `UNIQUE
  (user_id, rule_id, expected_date) WHERE rule_id IS NOT NULL`: one
  occurrence per rule and date, which makes materialization idempotent
  (`INSERT … ON CONFLICT DO NOTHING`).
- `ux_scheduled_occurrences_user_id_matched_transaction_id` — `UNIQUE
  (user_id, matched_transaction_id) WHERE matched_transaction_id IS NOT
  NULL`: a transaction settles at most one occurrence.
- `ix_scheduled_occurrences_user_id_expected_date (user_id, expected_date ASC,
  id ASC)`: the list order.

### Deviations from the brief's literal DDL (Milestone 5)

1. **Certainty CHECKs test `certainty IS NOT NULL` explicitly.** A CHECK
   passes when it evaluates to NULL, and `NULL IN ('CONFIRMED','ESTIMATED')`
   is NULL, so the literal form accepted an `INCOME` row with no certainty.
   Found by a test; both CHECKs are hardened.
2. **Matched-transaction FK name.** The full name
   `fk_scheduled_occurrences_user_id_matched_transaction_id_transactions` is
   68 bytes, and PostgreSQL silently truncates identifiers to 63. It is
   `fk_scheduled_occurrences_user_id_matched_txn_id_transactions` (60); a
   test asserts every M5 constraint and index name is at most 63 bytes.

### Recurrence and materialization ([ADR-0005](decisions/ADR-0005.md))

`backend/app/domain/recurrence.py` is pure (no I/O, no clock):

- `WEEKLY`/`BIWEEKLY`: `anchor + n × 7/14 days`.
- `MONTHLY`/`QUARTERLY`/`YEARLY`: `anchor + n × 1/3/12 months`, computed from
  the **anchor** each time and clamped to the month's last day (31 Jan →
  28/29 Feb → 31 Mar; 29 Feb → 28 Feb in common years). Dates never drift.
- `end_date` is inclusive.

On every rule create or update the service materializes the window
`[max(anchor, today − 31 days), today + 372 days]`, where `today` is the
local date in the profile timezone:

- missing dates are inserted as `PENDING` (unique index, `ON CONFLICT DO
  NOTHING`);
- **future** `PENDING` rows (`expected_date >= today`) still on the schedule
  follow the rule's account, category, title, amount and certainty;
- future `PENDING` rows no longer on the schedule, and all of them when the
  rule is deactivated, become `SKIPPED` with an explanatory
  `settlement_note`;
- overdue `PENDING` rows and settled or skipped rows are never touched.

## Milestone 6 tables (revision `0006_savings_goals_and_csv_import`)

The four tables follow the Milestone 3-5 pattern: owned by `fde_migrator`,
`REVOKE ALL` from `PUBLIC`/`anon`/`authenticated`, `ENABLE` + `FORCE ROW
LEVEL SECURITY`, one `<table>_owner_isolation` policy (`AS PERMISSIVE FOR ALL
TO fde_rls_user`, `USING` and `WITH CHECK` both the fail-closed
`app.current_user_id` predicate), `UNIQUE (user_id, id)` and tenant-safe
composite FKs. `fde_rls_user` gets **`SELECT, INSERT, UPDATE` on all four and
never `DELETE`** ([ADR-0009](decisions/ADR-0009.md)): goals are archived,
allocations skipped, and import batches and rows are kept as the audit trail
of what was imported. No other role has any privilege on them. The revision
creates no function or trigger and needs no role switch, but it runs only
through `infra/postgres/run-migrations.sh`. Revision 0006 brought the total
to 16 RLS policies (17 since Milestone 8).

Every nullable composite FK uses the PostgreSQL 15+ column-list action
`ON DELETE SET NULL (<column>)`, so deleting a parent clears only that column
and never the shared, NOT NULL `user_id`.

### `app.savings_goals`

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | PK; FK `user_id → user_profiles` |
| `name` | `varchar(120)` | |
| `target_amount_inr` | `numeric(14,2)` | `CHECK (target_amount_inr > 0)` |
| `target_date` | `date` | nullable |
| `dedicated_account_id` | `uuid` | nullable; composite FK → `accounts` **`ON DELETE SET NULL (dedicated_account_id)`** |
| `is_archived` | `boolean` | default `false` |
| `note` | `varchar(280)` | nullable |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

`ux_savings_goals_user_id_active_name` — `UNIQUE (user_id, lower(name))
WHERE NOT is_archived`: active goal names are unique per user, ignoring case;
an archived goal frees its name (the API maps the violation to
`409 GOAL_NAME_CONFLICT`).

### `app.planned_savings_allocations`

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | as above |
| `goal_id` | `uuid` | composite FK → `savings_goals` (no action: a goal with allocations cannot be deleted) |
| `source_account_id` | `uuid` | nullable; composite FK → `accounts` **`ON DELETE SET NULL (source_account_id)`** |
| `allocation_mode` | `varchar(20)` | default and only value `EARMARK` (CHECK) |
| `allocation_date` | `date` | |
| `amount_inr` | `numeric(14,2)` | `> 0` |
| `status` | `varchar(20)` | `PLANNED` (default), `COMPLETED`, `SKIPPED` |
| `note` | `varchar(280)` | nullable |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

Index `ix_planned_savings_allocations_user_id_allocation_date (user_id,
allocation_date ASC, id ASC)`. An EARMARK allocation is a plan: it never moves
money or creates a transaction. Goal totals are computed on read:
`planned_total_inr` (PLANNED), `completed_total_inr` (COMPLETED),
`earmarked_total_inr` (both) and `progress_pct = earmarked × 100 / target`,
rounded half-up to two decimals and **not capped** at 100.

### `app.csv_import_batches`

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | as above |
| `account_id` | `uuid` | composite FK → `accounts` |
| `filename` | `varchar(255)` | as sent by the client |
| `file_sha256` | `char(64)` | SHA-256 of the raw uploaded bytes |
| `status` | `varchar(20)` | `PREVIEWED` (default), `COMMITTED`, `FAILED` (allowed by the CHECK, never written today) |
| `total_rows`, `valid_rows`, `duplicate_rows`, `error_rows`, `imported_rows` | `integer` | default 0; each `>= 0` |
| `committed_at` | `timestamptz` | set exactly when `status = 'COMMITTED'` (`ck_csv_import_batches_committed_at`) |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

### `app.csv_import_rows`

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | as above |
| `batch_id` | `uuid` | composite FK → `csv_import_batches` (no action) |
| `row_number` | `integer` | `>= 1`; the data-row position in the file (the header is not counted, blank lines are skipped); `UNIQUE (user_id, batch_id, row_number)` |
| `row_fingerprint` | `char(64)` | see [CSV import](#csv-import-backendappdomaincsv_importpy) |
| `status` | `varchar(20)` | `VALID`, `DUPLICATE`, `ERROR`, `IMPORTED`, `SKIPPED` |
| `parsed_txn_date` | `date` | nullable |
| `parsed_txn_type` | `varchar(20)` | nullable; `EXPENSE`, `INCOME` or `REFUND` |
| `parsed_amount_inr` | `numeric(14,2)` | nullable; `> 0` when set |
| `parsed_merchant_or_title` | `varchar(160)` | nullable |
| `parsed_category_id` | `uuid` | nullable; composite FK → `categories` **`ON DELETE SET NULL (parsed_category_id)`** |
| `error_message` | `varchar(280)` | nullable; the first problem found in an ERROR row, or the duplicate explanation |
| `created_transaction_id` | `uuid` | nullable; composite FK → `transactions` **`ON DELETE SET NULL (created_transaction_id)`** |
| `created_at` | `timestamptz` | `now()` |

Index `ix_csv_import_rows_user_id_row_fingerprint (user_id,
row_fingerprint)`.

### Deviations from the brief's literal DDL (Milestone 6)

1. **`ck_csv_import_batches_row_counts`**: `valid_rows + duplicate_rows +
   error_rows = total_rows AND imported_rows <= valid_rows`. The counters can
   never disagree with each other. Because PostgreSQL reports the first
   failing CHECK in name order, a negative `total_rows` or `valid_rows` now
   fails on this constraint first; a test pins every CHECK definition from the
   catalog.
2. **`ck_csv_import_rows_parsed_fields`**: an `ERROR` row must have an
   `error_message`; every other row must have its date, type, amount and
   title.
3. **`ck_csv_import_rows_created_transaction`**: only an `IMPORTED` row may
   point at a transaction.
4. **Abbreviated FK names.** The full names would exceed PostgreSQL's 63-byte
   identifier limit (it truncates silently), so two names abbreviate:
   `fk_planned_savings_allocations_user_id_source_acct_id_accounts` (62 bytes)
   and `fk_csv_import_rows_user_id_created_txn_id_transactions`. A test asserts
   every M6 constraint and index name is at most 63 bytes.

### CSV import (`backend/app/domain/csv_import.py`)

The parser and deduplicator are pure: no I/O, no clock, no database, no
floats (`Decimal` only).

- **Limits:** at most 2 MiB (2,097,152 bytes) of raw body (`413
  CSV_FILE_TOO_LARGE`) and 2,000 data rows (`422 CSV_TOO_MANY_ROWS`).
- **Encoding:** UTF-8; a leading BOM is stripped; anything else is `422
  CSV_INVALID_ENCODING`. Quoting errors are `422 CSV_MALFORMED`; a header
  with no data rows is `422 CSV_NO_DATA_ROWS`.
- **Header detection** (case, spaces, `_` and `-` ignored): date = `date`,
  `txn date`, `transaction date`, `value date`; title = `merchant or title`,
  `title`, `merchant`, `description`, `narration`, `particulars`; amount =
  either one signed `amount` column (optional `type`/`direction` column with
  `expense`/`debit`/`dr`, `income`/`credit`/`cr` or `refund`) **or** a
  `debit`/`withdrawal` plus `credit`/`deposit` pair; optional `category`.
  A header with neither style, or with both, is `422
  CSV_HEADER_NOT_RECOGNIZED`.
- **Amounts:** `₹`, `INR` or `Rs` before or after the number; Western
  (`1,250,000.50`) or Indian (`12,50,000.50`) grouping; a leading `-` or
  surrounding parentheses mean negative; at most 12 integer digits and 2
  decimals. In signed mode a negative amount is a debit (`EXPENSE`) and a
  positive one a credit (`INCOME`) unless the type column says otherwise; in
  split mode a zero or blank cell counts as empty and exactly one side must
  be filled.
- **Dates:** `YYYY-MM-DD`, `DD/MM/YYYY` or `DD-MM-YYYY` (day first, ASCII
  digits only), a real calendar date between 2000-01-01 and 2999-12-31.
- **Rows** that fail to parse are kept as `ERROR` rows with the first problem
  found; titles are whitespace-collapsed and truncated to 160 characters; a
  category cell is matched case-insensitively against the user's active
  categories of the right kind (no match → uncategorised).
- **Fingerprint:** `SHA-256` over `account_id`, `txn_date`, `amount_inr`
  (two decimals), `direction`, the normalized title (case-folded,
  whitespace collapsed) and the row's **occurrence index** among identical
  rows earlier in the same file, joined with `\x1f`. Two genuinely
  identical rows in one statement therefore get different fingerprints.
- **Duplicates:** existing non-voided transactions on the same account in
  the file's date range are fingerprinted the same way (in `created_at, id`
  order), and any VALID row whose fingerprint matches becomes `DUPLICATE`.
  Commit repeats the check under lock, so a second batch previewed before the
  first was committed cannot import the same rows twice. Voiding an imported
  transaction makes its row importable again.

## Milestone 8 table (revision `0007_purchase_scenarios`)

`app.purchase_scenarios` (application table 15 of 18) follows the
Milestone 3-6 pattern: owned by `fde_migrator`, `REVOKE ALL` from
`PUBLIC`/`anon`/`authenticated`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, one
`purchase_scenarios_owner_isolation` policy (`AS PERMISSIVE FOR ALL TO
fde_rls_user`, `USING` and `WITH CHECK` both the fail-closed
`app.current_user_id` predicate) and `UNIQUE (user_id, id)`. `fde_rls_user`
gets **`SELECT, INSERT, UPDATE` and never `DELETE`**
([ADR-0009](decisions/ADR-0009.md)): a scenario is archived, never deleted.
No other role has any privilege on it. The revision creates no function or
trigger and needs no role switch, but runs only through
`infra/postgres/run-migrations.sh`. Head has **17 RLS policies**.

A scenario stores **only the inputs** of a simulation; results are
recomputed on every evaluation and never stored
([ADR-0010](decisions/ADR-0010.md)).

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | PK (`gen_random_uuid()`); FK `user_id → user_profiles (user_id)` |
| `title` | `varchar(160)` | `CHECK (btrim(title) <> '')` |
| `purchase_amount_inr` | `numeric(14,2)` | `> 0` |
| `target_date` | `date` | |
| `horizon_days` | `integer` | default 30; `BETWEEN 1 AND 365` |
| `income_certainty` | `varchar(24)` | `CONFIRMED_ONLY` (default) or `INCLUDE_ESTIMATED` |
| `emi_mode` | `varchar(24)` | nullable; `REDUCING_BALANCE`, `FLAT_RATE` or `NO_COST_EMI` |
| `down_payment_inr` | `numeric(14,2)` | default `0.00`; `>= 0 AND < purchase_amount_inr` |
| `tenure_months` | `integer` | nullable; `BETWEEN 1 AND 120` |
| `annual_interest_rate_pct` | `numeric(6,3)` | nullable; `BETWEEN 0 AND 100` |
| `processing_fee_inr` | `numeric(14,2)` | default `0.00`; `>= 0` |
| `apply_gst_on_interest` | `boolean` | default `false` |
| `notes` | `text` | nullable (the API caps it at 2,000 characters) |
| `is_archived` | `boolean` | default `false` |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

- `ck_purchase_scenarios_emi_terms`: `emi_mode`, `tenure_months` and
  `annual_interest_rate_pct` are all NULL (a cash purchase) or all set.
- Index `ix_purchase_scenarios_user_id_created_at (user_id, created_at DESC,
  id DESC)` serves the newest-first list.
- Every constraint and index name is at most 63 bytes (asserted by
  `test_m8_schema_rls.py`).

### Deviations from the brief's literal DDL (Milestone 8)

1. **FK column.** The brief's DDL says `REFERENCES app.user_profiles(id)`;
   the profile key is `user_id` (revision 0002), so the FK is
   `fk_purchase_scenarios_user_id_user_profiles FOREIGN KEY (user_id)
   REFERENCES app.user_profiles (user_id)`, like every earlier table.
2. **`ck_purchase_scenarios_cash_only_defaults`** (hardening): `emi_mode IS
   NOT NULL OR (down_payment_inr = 0 AND processing_fee_inr = 0 AND NOT
   apply_gst_on_interest)`, so a cash-only scenario cannot carry stray EMI
   values. Because PostgreSQL reports the first failing CHECK in name order,
   a non-positive `purchase_amount_inr` is reported as
   `ck_purchase_scenarios_down_payment_inr_range` (`down_payment_inr <
   purchase_amount_inr` fails too); a test pins every CHECK definition from
   the catalog.

## Milestone 10 tables (revision `0008_idempotency_and_audit_events`)

Two tables (application tables 16 and 17 of 18) follow the Milestone 3-8
pattern: owned by `fde_migrator`, `REVOKE ALL` from
`PUBLIC`/`anon`/`authenticated`, `ENABLE` + `FORCE ROW LEVEL SECURITY` and one
`<table>_owner_isolation` policy (`AS PERMISSIVE FOR ALL TO fde_rls_user`,
`USING` and `WITH CHECK` both the fail-closed `app.current_user_id`
predicate). No other role has any privilege on either table. The revision
needs no role switch but runs only through
`infra/postgres/run-migrations.sh`. Head has **19 RLS policies** and three
functions in `app`. Every constraint, index, function and trigger name is at
most 63 bytes (asserted by `test_m10_schema_rls.py`).

### `app.idempotency_keys` ([ADR-0009](decisions/ADR-0009.md))

`fde_rls_user`: **`SELECT, INSERT, UPDATE` and never `DELETE`**. One row per
claimed key; the protocol is described under *Fenced two-transaction
idempotency* in [API_CONTRACTS.md](API_CONTRACTS.md).

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | PK (`gen_random_uuid()`); FK `user_id → user_profiles (user_id)` |
| `method` | `varchar(10)` | `POST`, `PUT` or `PATCH` |
| `route_template` | `varchar(160)` | not blank; the full template, e.g. `/api/v1/transactions/{transaction_id}/void` |
| `idempotency_key` | `varchar(128)` | not blank; the header value exactly as sent |
| `request_hash` | `char(64)` | lower-case hex (`^[0-9a-f]{64}$`) |
| `claim_token` | `uuid` | a fresh token for every claim and re-claim |
| `status` | `varchar(20)` | `IN_PROGRESS` (default) or `COMPLETED` |
| `locked_until` | `timestamptz` | the lease: `now() + 60 s` when claimed; `now()` when released |
| `expires_at` | `timestamptz` | `now() + 24 h` when claimed; `> created_at` |
| `response_status` | `integer` | NULL or `BETWEEN 200 AND 599` |
| `response_body` | `jsonb` | the stored response (SQL NULL while `IN_PROGRESS`) |
| `completed_at` | `timestamptz` | set on completion |
| `created_at`, `updated_at` | `timestamptz` | `now()` |

- `uq_idempotency_keys_user_method_route_key UNIQUE (user_id, method,
  route_template, idempotency_key)`: one claim per key, scoped to the user,
  the method and the route.
- `ck_idempotency_keys_status_response`: `IN_PROGRESS` has no
  `response_status`, `response_body` or `completed_at`; `COMPLETED` has a
  `response_status` and a `completed_at`.
- Index `ix_idempotency_keys_user_id_expires_at (user_id, expires_at)`.
- **Guard trigger** `trg_idempotency_keys_guard_update` (`BEFORE UPDATE FOR
  EACH ROW`) runs `app.trg_guard_idempotency_key_update()` (plpgsql, owner
  `fde_migrator`, `SECURITY INVOKER`, `SET search_path = ''`, `EXECUTE`
  revoked from `PUBLIC`). It raises SQLSTATE **`FDE03`** when the old row is
  `COMPLETED` and unexpired (`OLD.expires_at > now()`: a stored response can
  never be overwritten), and when an `IN_PROGRESS → COMPLETED` update changes
  the `claim_token` (a completion must keep the token it was claimed with).
  The trigger binds every role, the bootstrap superuser included.
- Rows are never deleted by the application: an expired row is re-claimed in
  place by the next request with the same key. Purging expired rows is an
  open item for a later milestone.

### `app.audit_events` (append-only)

`fde_rls_user`: **`SELECT, INSERT` only** (no `UPDATE`, no `DELETE`), so
the application can never change or remove an event.

| Column | Type | Rule |
|--------|------|------|
| `id`, `user_id` | `uuid` | PK (`gen_random_uuid()`); FK `user_id → user_profiles (user_id)` |
| `event_type` | `varchar(80)` | not blank, e.g. `transaction.voided` |
| `entity_type` | `varchar(64)` | not blank, e.g. `transaction` |
| `entity_id` | `uuid` | nullable |
| `request_id` | `varchar(64)` | nullable; the request's `X-Request-ID`, truncated to 64 characters |
| `idempotency_key` | `varchar(128)` | nullable; the request's key, if it sent one |
| `metadata` | `jsonb` | `NOT NULL DEFAULT '{}'`; `CHECK (jsonb_typeof(metadata) = 'object')` |
| `created_at` | `timestamptz` | `now()` (the transaction's start) |

- Indexes `ix_audit_events_user_id_created_at (user_id, created_at DESC, id
  DESC)` (the newest-first list) and
  `ix_audit_events_user_id_event_type_created_at (user_id, event_type,
  created_at DESC)` (the event filter).
- An event is inserted **in the same transaction as the change it
  describes** (`backend/app/services/audit.py`), so a rolled-back change
  leaves no event. Each event type has a fixed entity type and a fixed set
  of metadata keys; values are only ids, two-decimal amounts, ISO dates,
  counts, booleans and short status codes. Notes, titles, names, file names,
  CSV rows, tokens and secrets are never stored.

| Event | Entity | Metadata keys |
|-------|--------|---------------|
| `transaction.created` | `transaction` | `account_id`, `category_id`, `txn_type`, `status`, `amount_inr`, `txn_date` |
| `transaction.voided` | `transaction` | `account_id`, `txn_type`, `amount_inr`, `txn_date`, `status_to` |
| `transfer.created` | `transfer` | `from_account_id`, `to_account_id`, `amount_inr`, `transfer_date` |
| `transfer.voided` | `transfer` | the same plus `status_to` |
| `snapshot.created` | `balance_snapshot` | `account_id`, `balance_inr`, `boundary_mode`, `snapshot_date` |
| `csv_import.committed` | `csv_import_batch` | `account_id`, `total_rows`, `imported_rows`, `duplicate_rows`, `error_rows`, `skipped_rows`, `status_to` |
| `occurrence.settled_with_txn` | `scheduled_occurrence` | `account_id`, `transaction_id`, `expected_amount_inr`, `status_from`, `status_to` |
| `occurrence.settled_manual` | `scheduled_occurrence` | `account_id`, `expected_amount_inr`, `settled_amount_inr`, `settled_date`, `status_from`, `status_to` |
| `occurrence.skipped` | `scheduled_occurrence` | `account_id`, `expected_amount_inr`, `status_from`, `status_to` |
| `savings_goal.created` | `savings_goal` | `target_amount_inr`, `target_date`, `dedicated_account_id` |
| `savings_goal.archived` | `savings_goal` | `is_archived_from`, `is_archived_to` (only on a real transition) |
| `savings_allocation.created` | `savings_allocation` | `goal_id`, `source_account_id`, `allocation_mode`, `amount_inr`, `allocation_date`, `status` |
| `purchase_scenario.created` | `purchase_scenario` | `purchase_amount_inr`, `target_date`, `horizon_days`, `emi_mode` |
| `purchase_scenario.archived` | `purchase_scenario` | `is_archived_from`, `is_archived_to` (only on a real transition) |

### Deviations from the brief's literal DDL (Milestone 10)

1. **FK column.** As in every earlier revision, the FKs reference
   `app.user_profiles (user_id)`, the profile key.
2. **`request_id` is `varchar(64)`** as specified, but a client may send an
   `X-Request-ID` of up to 128 characters (Milestone 1); the event keeps its
   first 64.
3. **`status` is `varchar(20)`** (the brief gives no width).
4. **`response_body` may be NULL on a `COMPLETED` row** (a response without
   a body); every wired route returns one, so stored rows always have one.

## Milestone 11 table (revision `0009_account_deletion_requests`)

Revision `0009_account_deletion_requests` (revises
`0008_idempotency_and_audit_events`) adds **application table 18 of 18**, its
state-machine trigger and the four routines of the three-step deletion
pipeline ([ADR-0009](decisions/ADR-0009.md); roles per
[ADR-0007](decisions/ADR-0007.md)). Head has **39 RLS policies** (19 + 3 on the
new table + 17 executor policies) and nine functions in `app`. Every
constraint, index, trigger and policy name is at most 63 bytes (asserted by
`test_m11_schema_rls.py`).

### `app.account_deletion_requests`

Owned by `fde_migrator`; `REVOKE ALL` from `PUBLIC`/`anon`/`authenticated`;
`ENABLE` + `FORCE ROW LEVEL SECURITY`.

| Column | Type | Rule |
|--------|------|------|
| `id` | `uuid` | PK, `gen_random_uuid()` |
| `user_id` | `uuid` | `NOT NULL`, **no foreign key** (see below) |
| `status` | `varchar(32)` | `PENDING_AUTH_DELETION` (default), `AUTH_DELETED`, `FAILED`, `COMPLETED` |
| `requested_at` | `timestamptz` | `now()` |
| `auth_deleted_at` | `timestamptz` | set by Step 2; required for `AUTH_DELETED` and `COMPLETED` |
| `completed_at` | `timestamptz` | set exactly when `COMPLETED` |
| `failed_at`, `failure_stage` | `timestamptz`, `varchar(32)` | both set exactly when `FAILED`; stage `AUTH_DELETE` or `DB_PURGE` |
| `last_error` | `text` | sanitized summary, at most 500 characters (the routines store at most 200) |
| `attempt_count` | `integer` | `>= 0`, `+1` per claim |
| `requeue_count` | `integer` | `0..3` |
| `operator_reason` | `text` | NULL or 10–500 characters after trimming |
| `requeued_at` | `timestamptz` | set exactly when `requeue_count > 0` |
| `next_attempt_at` | `timestamptz` | `now()`; the claim's due time and the Step 3 backoff |
| `lease_token`, `lease_expires_at` | `uuid`, `timestamptz` | both set or both NULL; NULL on a `COMPLETED` row |
| `created_at`, `updated_at` | `timestamptz` | `now()`; the trigger sets `updated_at` on every update |

Indexes: `uq_account_deletion_requests_active_user` (**partial unique** on
`user_id` where `status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED',
'FAILED')`: at most one active request per user),
`ix_account_deletion_requests_user_id_requested_at` (latest request per
user) and `ix_account_deletion_requests_due` (`next_attempt_at` of
claimable rows).

**Why `user_id` has no foreign key.** The purge deletes the user's
`app.user_profiles` row. A FK would either block the purge, cascade away the
deletion record (`ON DELETE CASCADE`) or need `ON DELETE SET NULL` (which
loses whose account it was and breaks the lockout for a still-valid token).
`user_id` is therefore an opaque UUID: the `COMPLETED` row survives the purge
as the permanent record that the account was deleted, keeps `403
ACCOUNT_DELETION_IN_PROGRESS` in force for any token issued before the Auth
user was removed, and stops the API from re-provisioning an empty profile.
It holds no personal data beyond the UUID.

**Privileges and policies.**

| Role | Privileges | Policy |
|------|------------|--------|
| `fde_rls_user` | `SELECT, INSERT` (**no `UPDATE`, no `DELETE`**) | `account_deletion_requests_owner_read` (`FOR SELECT`, the fail-closed owner predicate); `account_deletion_requests_owner_insert` (`FOR INSERT`, owner predicate **and** a brand-new row: `status = 'PENDING_AUTH_DELETION'`, every state, error, lease and requeue column at its default) |
| `fde_deletion_executor` | `SELECT, UPDATE` | `account_deletion_requests_deletion_executor` (`FOR ALL`, `USING (true)`): a claim must see every user's due request. The role is `NOLOGIN`, has no members and acts only through the four routines |
| `fde_deletion_worker`, `fde_deletion_operator`, `fde_api_role`, `fde_integrity_validator`, `anon`, `authenticated`, `PUBLIC` | none | none |

`fde_integrity_validator` gets **no** privilege on this table: it never reads
it (the transfer validator checks only `transfers` and `transactions`).

### State machine (`app.trg_guard_account_deletion_transition()`, SQLSTATE `FDE04`)

`BEFORE UPDATE FOR EACH ROW`; owned by `fde_migrator`, `SECURITY INVOKER`,
`SET search_path = ''`, `EXECUTE` revoked from `PUBLIC`. It runs before the
`CHECK` constraints and for every role, the superuser included.

| From | Allowed to | Forbidden (raises `FDE04 ACCOUNT_DELETION_INVALID_TRANSITION`) |
|------|------------|-----------------------------------------------------------------|
| `PENDING_AUTH_DELETION` | itself (lease, attempt), `AUTH_DELETED`, `FAILED` | `COMPLETED` |
| `AUTH_DELETED` | itself (lease, attempt, Step 3 backoff), `COMPLETED` | `FAILED`, `PENDING_AUTH_DELETION` |
| `FAILED` | `PENDING_AUTH_DELETION` (operator requeue) | `AUTH_DELETED`, `COMPLETED`, any same-status update |
| `COMPLETED` | nothing | **any** update |

`id`, `user_id` and `requested_at` can never change.

### Routines (owned by `fde_deletion_executor`)

All four are `SECURITY DEFINER`, `SET search_path = ''`, with `EXECUTE`
revoked from `PUBLIC`. Routine errors use SQLSTATE **`FDE05`** with the
message `DELETION_REQUEST_NOT_FOUND`, `DELETION_WRONG_STATUS`,
`DELETION_LEASE_NOT_HELD`, `DELETION_INVALID_LEASE`, `DELETION_REASON_INVALID`,
`DELETION_REQUEUE_LIMIT` or `DELETION_REQUEUE_TOO_SOON`.

| Routine | `EXECUTE` | Does |
|---------|-----------|------|
| `app.claim_deletion_job(p_worker_lease_seconds integer DEFAULT 60)` | `fde_deletion_worker` | Picks one due row (`status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED')`, `next_attempt_at <= now()`, no lease or an expired one), oldest first, `FOR UPDATE SKIP LOCKED`; sets a fresh `lease_token`, `lease_expires_at = now() + lease`, `attempt_count + 1`; returns `(job_id, job_user_id, job_status, job_lease_token, job_lease_expires_at, job_attempt_count)` or no row. Lease 1–3600 s |
| `app.record_auth_deletion_result(p_request_id uuid, p_lease_token uuid, p_http_status integer, p_error_summary text DEFAULT NULL)` | `fde_deletion_worker` | Needs `PENDING_AUTH_DELETION` and the live lease. HTTP `200`, `204`, `404` → `AUTH_DELETED` (`auth_deleted_at = now()`, lease and `last_error` cleared, `next_attempt_at = now()`); anything else (including NULL: no response) → `FAILED` (`failure_stage = 'AUTH_DELETE'`, `last_error` sanitized, lease cleared). Returns the new status |
| `app.execute_user_purge(p_request_id uuid, p_lease_token uuid)` | `fde_deletion_worker` | Needs `AUTH_DELETED` and the live lease. Sets `app.current_user_id` (transaction-local) to the request's user, then in one sub-transaction deletes the user's rows from all 17 tables in FK-safe order, runs the deferred transfer validator (`FDE02`) at once (`SET CONSTRAINTS ALL IMMEDIATE`) and marks the request `COMPLETED` (`completed_at = now()`, lease cleared). On any error the sub-transaction rolls back, the request **stays `AUTH_DELETED`** (never `FAILED`) with `last_error = 'database purge failed (SQLSTATE …)'`, the lease cleared and `next_attempt_at = now() + 2^min(attempt_count, 6)` minutes, so the worker retries Step 3 directly. Returns `true` / `false` |
| `app.requeue_failed_deletion(p_request_id uuid, p_operator_reason text)` | `fde_deletion_operator` | Needs `FAILED`, a reason of 10–500 characters after trimming, `requeue_count < 3` and `failed_at` at least 5 minutes ago. `FAILED → PENDING_AUTH_DELETION`: `requeue_count + 1`, `operator_reason` (trimmed), `requeued_at = now()`, `failed_at`/`failure_stage`/`last_error`/lease cleared, `next_attempt_at = now()` |

Helper: `app.sanitize_deletion_error(text)` (`IMMUTABLE`, `SECURITY INVOKER`,
owner `fde_migrator`, `EXECUTE` for `fde_deletion_executor` only) redacts
bearer/API-key/password/secret/token phrases and JWT-shaped strings, replaces
non-printable characters and keeps 200 characters. The worker also strips
control characters before calling (a NUL byte cannot even be sent).

**Purge order (FK-safe):** `csv_import_rows`, `snapshot_transaction_decisions`,
`scheduled_occurrences`, `recurring_rules`, `planned_savings_allocations`,
`savings_goals`, `budgets`, `transactions`, `transfers`, `csv_import_batches`,
`balance_snapshots`, `purchase_scenarios`, `idempotency_keys`, `audit_events`,
`categories`, `accounts`, `user_profiles`.

### RLS for the executor (no `BYPASSRLS`)

`init-roles.sh` refuses `BYPASSRLS` on every role, so the executor gets
ordinary policies instead:

- on each of the 17 user-owned tables, `SELECT, DELETE` and one policy
  `<table>_deletion_executor` (`AS PERMISSIVE FOR ALL TO
  fde_deletion_executor`, `USING` and `WITH CHECK` the same fail-closed
  `app.current_user_id` predicate as the owner policies). Outside
  `execute_user_purge` (which sets the context to exactly one user) the
  executor sees and deletes nothing;
- the deferred transfer validator runs as `fde_integrity_validator` in that
  same owner context, so the deletion of a transfer and both its legs passes
  `FDE02`.

### Provisioning (v1.3.1 Section 1.2: migration-time role switch)

Like revision `0004`: `GRANT CREATE ON SCHEMA app TO fde_deletion_executor`,
`SET LOCAL ROLE fde_deletion_executor`, create the four routines, revoke
`EXECUTE` from `PUBLIC` and grant it to the worker or operator as their owner,
`RESET ROLE`, `REVOKE CREATE`. The membership that permits the switch
(`GRANT fde_deletion_executor TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE,
SET TRUE`) exists only while `infra/postgres/run-migrations.sh` runs; its
`EXIT` trap revokes it (`GRANTED BY` every recorded grantor) and fails closed
unless no membership remains, the executor has no `CREATE` on `app`, and each
routine is executor-owned, `SECURITY DEFINER` with `search_path = ''` and
executable only by its owner plus exactly the worker or the operator. The
downgrade needs the membership too, to drop the routines. Without the wrapper
the upgrade fails with "permission denied to set role" and rolls back
completely (asserted by `test_alembic.py`).

### Deviations from the brief (Milestone 11)

1. **`user_id` has no FK** to `user_profiles` (see above).
2. **Insert policy is stricter than "owner isolation":** a user can only
   insert a fresh `PENDING_AUTH_DELETION` row for themselves.
3. **Extra consistency `CHECK`s** tie the timestamps to the status
   (`failed_at`/`failure_stage` ⇔ `FAILED`, `completed_at` ⇔ `COMPLETED`,
   `auth_deleted_at` for `AUTH_DELETED`/`COMPLETED`, lease columns together,
   `requeued_at` ⇔ `requeue_count > 0`) and bound `last_error` (500) and
   `operator_reason` (10–500).
4. **Same-status updates of `FAILED` are forbidden** (the brief allows them
   only for the two in-flight statuses), so a `FAILED` row changes only by an
   operator requeue.
5. **Step 3 failure handling lives in the routine** (a sub-transaction with
   an exception block) rather than in the caller, so a failed purge can never
   leave half-deleted data and the backoff is set atomically.
6. **`failure_stage = 'DB_PURGE'`** is allowed by the `CHECK` but never
   written: a purge failure keeps `AUTH_DELETED`.

## Planned entities (later milestones)

None remain from the 18 tables of frozen v1.3. All live in schema `app`
(`Base.metadata` is pinned to `schema="app"` with a fixed naming convention).
