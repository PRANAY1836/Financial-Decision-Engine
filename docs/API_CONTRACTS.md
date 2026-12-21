# API Contracts

> **Provenance:** Written in Milestone 1, extended in Milestones 2-10. The endpoints below are implemented and covered by tests.

Base path: `/api/v1` (Architecture v1.3 foundation invariant). Every response
carries an `X-Request-ID` header. A valid client-supplied value (8–128 chars of
`[A-Za-z0-9._-]`) is echoed back; anything else is replaced with a UUID4.

## Standard error envelope

```json
{
  "error": {
    "code": "DATABASE_UNAVAILABLE",
    "message": "Database connectivity check failed.",
    "details": null,
    "request_id": "6f1c0a52-3f0e-4c35-9a1e-1d1b7b0f6b2e"
  }
}
```

| HTTP | `code` | When |
|------|--------|------|
| 401 | `UNAUTHORIZED` | Missing, malformed, expired, tampered, wrong-`iss`, wrong-`aud`, non-UUID-`sub` or unsupported-`alg` token. Sends `WWW-Authenticate: Bearer` |
| 403 | `ACCOUNT_DELETION_IN_PROGRESS` | The caller has an account-deletion request (any status, `COMPLETED` included) or `deletion_requested_at` is set: every authenticated route except `GET /api/v1/me/deletion` (Milestone 11) |
| 404 | `NOT_FOUND` | Unknown route; also an account or category id that does not exist, belongs to another user, or is not a UUID. Another user's resource is **never** a 403 |
| 409 | `DELETION_ALREADY_REQUESTED` | `POST /api/v1/me/deletion` while a request is active (Milestone 11) |
| 409 | `ACCOUNT_NAME_CONFLICT` | An active account with the same name (case-insensitive) exists |
| 409 | `CATEGORY_NAME_CONFLICT` | An active category of the same kind with the same name (case-insensitive) exists |
| 409 | `ACCOUNT_ARCHIVED` | Recording a snapshot on an archived account |
| 422 | `SNAPSHOT_BOUNDARY_IN_FUTURE` | The snapshot's `normalized_effective_at` is more than 5 s in the future (service check, or the DB trigger's SQLSTATE `FDE01`) |
| 422 | `SNAPSHOT_DATE_MISMATCH` | `AS_OF_TIMESTAMP`: the local date of `snapshot_time_at` in `snapshot_timezone` is not `snapshot_date` |
| 405 | `METHOD_NOT_ALLOWED` | Wrong method |
| 422 | `VALIDATION_ERROR` | Request validation failed. `details` is a list of `{loc, msg, type}`; submitted input is never echoed back |
| 500 | `INTERNAL_ERROR` | Unhandled exception (generic message, no internals) |
| 503 | `DATABASE_UNAVAILABLE` | Health check (or an authenticated request) could not reach PostgreSQL |
| 503 | `AUTH_UNAVAILABLE` | No JWKS signing keys could be obtained (never fetched and the endpoint is unreachable) |

## `GET /api/v1/health`

Liveness plus a live `SELECT 1` round trip as `fde_api_role` (`DATABASE_URL`).

**200 OK**

```json
{ "status": "ok", "database": "connected", "environment": "local", "request_id": "…" }
```

`environment` is the value of `APP_ENV` (`local` | `test` | `staging` | `production`).

**503 Service Unavailable**: standard envelope with code `DATABASE_UNAVAILABLE`.

## OpenAPI

Served at `/api/v1/openapi.json` and `/api/v1/docs` when `APP_ENV` is not
`production`. Both are disabled in production.

## Authentication

Every route except `GET /api/v1/health` requires
`Authorization: Bearer <Supabase access token>`. The token is verified locally
(see [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md)). The profile is
auto-provisioned on the first authenticated call.

## Conventions (all authenticated routes)

- **Timestamps** are ISO 8601 in UTC (`...Z`), from Milestone 3 on, for every
  resource including `/me`. Calendar dates (`snapshot_date`, `txn_date`,
  `transfer_date`) are `YYYY-MM-DD`.
- **Money** (`*_inr`) is a decimal **string** with exactly two places
  (`"125000.50"`), never a JSON number. On input, a plain decimal string
  (`^-?\d+(\.\d+)?$`, at most 2 places) or an integer is accepted. JSON
  floats, booleans, exponents, `NaN` and `Infinity` are rejected. The magnitude
  is at most `999999999999.99`.
- Request bodies reject unknown fields (`extra="forbid"`, 422).
- Every route below needs a valid Bearer token (401) and an active profile
  (403 `ACCOUNT_DELETION_IN_PROGRESS`).

## `GET /api/v1/me`

**200 OK**

```json
{
  "user_id": "4835c135-32ba-44d2-8c8c-ba9e63898f2d",
  "display_name": null,
  "timezone": "Asia/Kolkata",
  "currency_code": "INR",
  "safety_buffer_inr": "0.00",
  "default_horizon_days": 30,
  "default_income_certainty": "CONFIRMED_ONLY",
  "created_at": "2026-12-13T17:51:29.633710Z",
  "updated_at": "2026-12-13T17:51:29.633710Z"
}
```

`safety_buffer_inr` is always a fixed two-decimal **string**, never a JSON number.

## `PATCH /api/v1/me`

Body: at least one of the fields below. Unknown fields (`user_id`,
`currency_code`, `deletion_requested_at`, …) give 422.

| Field | Type | Rule |
|-------|------|------|
| `display_name` | string or `null` | Trimmed, 1–120 chars; `null` clears it |
| `timezone` | string | IANA name (`zoneinfo.available_timezones()`) |
| `safety_buffer_inr` | decimal **string** (or integer) | `>= 0`, at most 2 decimal places, fits `NUMERIC(14,2)` (max `999999999999.99`). JSON floats, `NaN` and `Infinity` are rejected |
| `default_horizon_days` | integer | `1..365` (strict: no strings or floats) |
| `default_income_certainty` | string | `CONFIRMED_ONLY` or `INCLUDE_ESTIMATED` |

`null` is rejected for every field except `display_name`. On success it sets
`updated_at = now()` and returns the updated profile (same shape as `GET`).
Errors: 401, 403 `ACCOUNT_DELETION_IN_PROGRESS`, 422 `VALIDATION_ERROR`.

## Accounts (Milestone 3)

### Account object

```json
{
  "id": "0b8f0c1e-5d0e-4e47-9a3c-3f2a1f6d9c11",
  "name": "HDFC Savings",
  "account_type": "BANK_SAVINGS",
  "currency_code": "INR",
  "is_archived": false,
  "created_at": "2026-12-01T09:00:00Z",
  "updated_at": "2026-12-01T09:00:00Z",
  "latest_snapshot": { "...": "snapshot object, or null" },
  "freshness_status": "FRESH",
  "snapshot_age_days": 1
}
```

- `account_type` is one of `BANK_SAVINGS`, `BANK_CURRENT`, `CASH`, `WALLET`.
  `currency_code` is always `INR`.
- `latest_snapshot` is the **anchor** as of the request time. It is the
  latest snapshot with `normalized_effective_at <= now`, ordered by
  `normalized_effective_at`, `cutoff_rank`, `created_at` and `id`, all
  descending. It is `null` when there is none.
- `freshness_status`:
  - `FRESH`: under 7 days.
  - `WARNING`: 7 to under 30 days.
  - `CRITICAL`: 30 days or more.
  - `MISSING`: no anchor.
- `snapshot_age_days` is the age in whole days, rounded down, or `null`.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/accounts` | `{name, account_type}`. `name` is trimmed, 1–100 chars | **201** account | 409 `ACCOUNT_NAME_CONFLICT`, 422 |
| `GET /api/v1/accounts` | `?include_archived=true\|false` (default `false`) | **200** list: active first, then by name, case-insensitive | |
| `GET /api/v1/accounts/{account_id}` | | **200** account | 404 |
| `PATCH /api/v1/accounts/{account_id}` | Any of `name`, `account_type`, `is_archived` (strict boolean). At least one; none may be `null`. `currency_code`, `user_id`, `id` → 422 | **200** account; sets `updated_at` | 404, 409 `ACCOUNT_NAME_CONFLICT` (including when unarchiving into a name clash), 422 |

Accounts are never deleted. Archiving sets `is_archived: true`. An archived
account keeps its snapshots, and its name can be reused by an active account.

## Balance snapshots (Milestone 3)

### `POST /api/v1/accounts/{account_id}/snapshots`

| Field | Type | Rule |
|-------|------|------|
| `balance_inr` | money string | Required, **signed** (an overdraft may be negative) |
| `balance_basis` | string | `AVAILABLE` (default) or `LEDGER` |
| `boundary_mode` | string | `START_OF_DAY`, `AS_OF_TIMESTAMP` or `END_OF_DAY` |
| `snapshot_date` | `YYYY-MM-DD` | Required; `2000-01-01`..`2999-12-31` (the real upper bound is the future rule below) |
| `snapshot_time_at` | ISO 8601 **with offset** | Required for `AS_OF_TIMESTAMP` and forbidden otherwise; naive timestamps are rejected |
| `snapshot_timezone` | IANA name | Optional; defaults to the profile `timezone` |
| `note` | string | Optional, trimmed, at most 280 chars; blank becomes `null` |

The server derives the remaining fields:

| Field | `START_OF_DAY` | `AS_OF_TIMESTAMP` | `END_OF_DAY` |
|-------|----------------|-------------------|--------------|
| `cutoff_rank` | 1 | 2 | 3 |
| `normalized_effective_at` | Local 00:00 of `snapshot_date` | `snapshot_time_at` | Local 23:59:59.999999 (start of next local day − 1 µs) |

Responses:

- **201**: the snapshot object.
- **404**: unknown or foreign account.
- **409 `ACCOUNT_ARCHIVED`**.
- **422 `SNAPSHOT_DATE_MISMATCH`**.
- **422 `SNAPSHOT_BOUNDARY_IN_FUTURE`**: when `normalized_effective_at > now + 5 s`.
  An `END_OF_DAY` snapshot for *today* is therefore in the future until the
  local day ends.
- **422 `VALIDATION_ERROR`**.

Snapshots are immutable: there is no `PATCH` or `DELETE`.

```json
{
  "id": "6a0f…",
  "account_id": "0b8f…",
  "balance_inr": "125000.50",
  "balance_basis": "AVAILABLE",
  "boundary_mode": "END_OF_DAY",
  "cutoff_rank": 3,
  "snapshot_date": "2026-12-12",
  "snapshot_time_at": null,
  "snapshot_timezone": "Asia/Kolkata",
  "normalized_effective_at": "2026-12-12T18:29:59.999999Z",
  "note": null,
  "created_at": "2026-12-13T09:00:00Z"
}
```

### `GET /api/v1/accounts/{account_id}/snapshots`

- `?limit=1..500` (default 100).
- **200**: the list in anchor order, newest effective boundary first. It
  includes snapshots whose boundary is still within the 5 s tolerance.
- **404**: unknown or foreign account. Works for archived accounts.

## Categories (Milestone 3)

```json
{
  "id": "…",
  "name": "Groceries",
  "kind": "EXPENSE",
  "is_system": true,
  "is_archived": false,
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `GET /api/v1/categories` | `?kind=EXPENSE\|INCOME`, `?include_archived=true\|false` (default `false`) | **200** list ordered by kind, archived last, then name | 422 (bad `kind`) |
| `POST /api/v1/categories` | `{name, kind}`. `name` is trimmed, 1–80 chars | **201** category (`is_system: false`) | 409 `CATEGORY_NAME_CONFLICT`, 422 |
| `PATCH /api/v1/categories/{category_id}` | `name` and/or `is_archived` (strict boolean). `kind` and `is_system` cannot change | **200** category | 404, 409 `CATEGORY_NAME_CONFLICT`, 422 |

The first `GET /api/v1/categories` for a user with no system categories seeds
the 14 starter categories:

- **10 EXPENSE:** Rent & Housing, Groceries, Dining & Food Delivery,
  Transport & Fuel, Utilities & Bills, Subscriptions, Healthcare, Shopping,
  Education, Miscellaneous.
- **4 INCOME:** Salary, Freelance / Side Income, Interest & Refunds,
  Other Income.

Seeding is idempotent and safe when several first requests arrive at once.
Archived starters are not re-created.

## Transactions (Milestone 4)

```json
{
  "id": "…",
  "account_id": "…",
  "category_id": "…",
  "transfer_id": null,
  "txn_type": "EXPENSE",
  "direction": "DEBIT",
  "amount_inr": "1250.50",
  "txn_date": "2026-12-10",
  "txn_time_at": "2026-12-10T09:00:00Z",
  "merchant_or_title": "Big Basket",
  "note": null,
  "status": "POSTED",
  "voided_at": null,
  "void_reason": null,
  "import_batch_id": null,
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

- `import_batch_id` (Milestone 6) is the CSV import batch that created the
  transaction, or `null` for manual transactions and transfer legs.
- Voiding a transaction that settles a scheduled occurrence (Milestone 6,
  closes M5 open item 10) reopens that occurrence in the same database
  transaction: it becomes `PENDING` with `matched_transaction_id`,
  `settled_date`, `settled_amount_inr`, `settlement_timezone`, `settled_at`
  and `settlement_note` all cleared. Manual settlements are not affected.
- `amount_inr` is always **positive** (`> 0`, at most `999999999999.99`); the
  sign is carried by `direction`. The client never sends `direction`: the API
  derives it (`EXPENSE` → `DEBIT`; `INCOME`, `REFUND` → `CREDIT`; transfer legs
  `TRANSFER_OUT` → `DEBIT`, `TRANSFER_IN` → `CREDIT`).
- Transactions are **voided, never deleted** (there is no `DELETE` route, and
  no database role has `DELETE`).
- Transfer legs (`TRANSFER_OUT`/`TRANSFER_IN`, with `transfer_id`) appear in
  the list but are created and voided only through `/transfers`.
- Category rule: `EXPENSE` and `REFUND` need an `EXPENSE` category; `INCOME`
  needs an `INCOME` category. The category is optional (null = uncategorised).
- Dates are accepted from `2000-01-01` to `2999-12-31`; there is no
  future-date restriction (pending and planned entries are allowed).
- An archived account blocks **new** transactions only. Existing ones on it
  can still be edited and voided.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/transactions` | `{account_id, txn_type: EXPENSE\|INCOME\|REFUND, amount_inr, txn_date, merchant_or_title (1–160, trimmed), category_id?, txn_time_at? (with offset), note? (≤ 280), status?: POSTED\|PENDING (default POSTED)}` | **201** transaction | 404 (account or category unknown or another user's), 409 `ACCOUNT_ARCHIVED`, 409 `CATEGORY_ARCHIVED`, 422 `CATEGORY_KIND_MISMATCH`, 422 (`TRANSFER_OUT`/`TRANSFER_IN`, `direction`, non-positive or float amount, `VOIDED`, …) |
| `GET /api/v1/transactions` | `?account_id`, `?category_id`, `?txn_type`, `?status`, `?from_date`, `?to_date` (inclusive), `?include_voided=false`, `?limit=1..200` (default 50), `?offset≥0` (default 0) | **200** list ordered by `txn_date DESC, created_at DESC, id DESC` | 422 (bad enum, malformed id, `from_date > to_date`, limit out of range) |
| `GET /api/v1/transactions/{transaction_id}` | | **200** transaction | 404 |
| `PATCH /api/v1/transactions/{transaction_id}` | any of `amount_inr`, `category_id` (nullable), `txn_date`, `txn_time_at` (nullable), `merchant_or_title`, `note` (nullable), `status: POSTED\|PENDING`; at least one | **200** transaction | 404, 409 `TRANSFER_MANAGED_SEPARATELY`, 409 `TRANSACTION_VOIDED`, 409 `CATEGORY_ARCHIVED`, 422 `CATEGORY_KIND_MISMATCH`, 422 (other fields such as `txn_type`, `account_id`, nulls for required fields) |
| `POST /api/v1/transactions/{transaction_id}/void` | optional `{void_reason?: ≤ 200}` | **200** transaction (`status: VOIDED`, `voided_at`) | 404, 409 `TRANSFER_MANAGED_SEPARATELY`, 409 `TRANSACTION_ALREADY_VOIDED` |

`include_voided=false` hides `VOIDED` rows; an explicit `?status=VOIDED`
wins and lists only voided rows.

## Transfers (Milestone 4)

```json
{
  "id": "…",
  "from_account_id": "…",
  "to_account_id": "…",
  "amount_inr": "5000.00",
  "transfer_date": "2026-12-11",
  "transfer_time_at": null,
  "note": null,
  "status": "POSTED",
  "voided_at": null,
  "out_transaction_id": "…",
  "in_transaction_id": "…",
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/transfers` | `{from_account_id, to_account_id, amount_inr, transfer_date, transfer_time_at?, note?}` | **201** transfer. In one database transaction: the header, a `TRANSFER_OUT`/`DEBIT` leg on the source ("Transfer to {to}") and a `TRANSFER_IN`/`CREDIT` leg on the destination ("Transfer from {from}") | 404 (either account unknown or another user's), 409 `ACCOUNT_ARCHIVED` (either side), 422 (same account twice, non-positive amount, …), 500 `TRANSFER_INTEGRITY_VIOLATION` |
| `GET /api/v1/transfers` | `?include_voided=false`, `?limit=1..200` (default 50), `?offset≥0` | **200** list ordered by `transfer_date DESC, created_at DESC, id DESC` | 422 |
| `POST /api/v1/transfers/{transfer_id}/void` | optional `{void_reason?}` (applied to both legs) | **200** transfer (`status: VOIDED`). The header and both legs are voided atomically | 404, 409 `TRANSFER_ALREADY_VOIDED`, 500 `TRANSFER_INTEGRITY_VIOLATION` |

**`500 TRANSFER_INTEGRITY_VIOLATION`**: the deferred database validator
(SQLSTATE `FDE02`, see [DATA_MODEL.md](DATA_MODEL.md)) rejected the COMMIT, so
nothing was saved. The API's own writes always produce a balanced transfer,
so this means a server bug, not a client error. The database text is never
returned.

## Snapshot transaction decisions (Milestone 4)

Whether a transaction on the same account is already reflected in a balance
snapshot ([ADR-0001](decisions/ADR-0001.md)).

```json
{
  "id": "…",
  "account_id": "…",
  "snapshot_id": "…",
  "transaction_id": "…",
  "decision": "EXCLUDED_FROM_SNAPSHOT",
  "reason": "after cutoff",
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

| Method & path | Body | Success | Errors |
|---------------|------|---------|--------|
| `PUT /api/v1/accounts/{account_id}/snapshots/{snapshot_id}/decisions/{transaction_id}` | `{decision: INCLUDED_IN_SNAPSHOT\|EXCLUDED_FROM_SNAPSHOT, reason?: ≤ 200}` | **200** decision (insert, or replace the existing one; the `id` is kept) | 404 (account, snapshot or transaction unknown, another user's, or not on this account), 422 |
| `GET /api/v1/accounts/{account_id}/snapshots/{snapshot_id}/decisions` | | **200** list ordered by `created_at, id` | 404 |

Voided transactions may still carry a decision.

## Budgets (Milestone 5)

```json
{
  "id": "…",
  "category_id": "…",
  "category_name": "Groceries",
  "month": "2026-12",
  "month_start": "2026-12-01",
  "limit_inr": "12000.00",
  "spent_inr": "3000.50",
  "remaining_inr": "8999.50",
  "utilization_pct": "25.00",
  "is_over_budget": false,
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

- `month` is `YYYY-MM` (years 2000–2999); anything else is 422.
- `spent_inr` = non-voided `EXPENSE` minus non-voided `REFUND` transactions
  in that category with `txn_date` inside the month, computed in SQL with
  exact decimals. It can be negative (refunds larger than spending).
- `remaining_inr = limit_inr − spent_inr` (negative when over).
- `utilization_pct = spent_inr × 100 / limit_inr`, rounded half-up to two
  decimals, as a decimal string. `is_over_budget = spent_inr > limit_inr`.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `PUT /api/v1/budgets/{category_id}/{month}` | `{limit_inr}` (positive decimal string, ≤ `999999999999.99`) | **200** budget (upsert: a second `PUT` changes the limit and keeps the `id`) | 404 (category unknown, malformed or another user's), 409 `CATEGORY_ARCHIVED`, 422 `BUDGET_CATEGORY_MUST_BE_EXPENSE`, 422 (bad month, non-positive or float limit, extra fields) |
| `GET /api/v1/budgets?month=YYYY-MM` | `month` required | **200** list ordered by category name, then id | 422 |
| `DELETE /api/v1/budgets/{budget_id}` | | **204** | 404 |

## Recurring rules (Milestone 5)

```json
{
  "id": "…",
  "account_id": "…",
  "category_id": null,
  "title": "Rent",
  "rule_type": "EXPENSE",
  "amount_inr": "25000.00",
  "certainty": null,
  "cadence": "MONTHLY",
  "anchor_date": "2026-01-31",
  "end_date": null,
  "is_active": true,
  "note": null,
  "created_at": "…Z",
  "updated_at": "…Z",
  "materialized": {"created": 13, "updated": 0, "skipped": 0}
}
```

- `materialized` is returned by `POST` and `PATCH` only: how many
  occurrences the write created, updated and auto-skipped (see
  [DATA_MODEL.md](DATA_MODEL.md#recurrence-and-materialization-adr-0005)).
- `INCOME` rules need `certainty` `CONFIRMED` or `ESTIMATED`; `EXPENSE` rules
  must not send one (422 `VALIDATION_ERROR`).
- `rule_type` cannot be changed after creation (422; create a new rule).
- Rules are deactivated with `PATCH {"is_active": false}`, never deleted.
  Deactivating skips every future `PENDING` occurrence; reactivating
  re-creates only dates that have no row yet.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/recurring-rules` | `{account_id, title (1–160), rule_type: EXPENSE\|INCOME, amount_inr, cadence: WEEKLY\|BIWEEKLY\|MONTHLY\|QUARTERLY\|YEARLY, anchor_date, certainty?, category_id?, end_date? (≥ anchor_date), note? (≤ 280)}` | **201** rule + `materialized` | 404 (account or category), 409 `ACCOUNT_ARCHIVED`, 409 `CATEGORY_ARCHIVED`, 422 `CATEGORY_KIND_MISMATCH`, 422 `VALIDATION_ERROR` |
| `GET /api/v1/recurring-rules` | `?include_inactive=false` | **200** list ordered active first, then title, id | 422 |
| `GET /api/v1/recurring-rules/{rule_id}` | | **200** rule | 404 |
| `PATCH /api/v1/recurring-rules/{rule_id}` | any of `account_id`, `category_id` (nullable), `title`, `amount_inr`, `certainty`, `cadence`, `anchor_date`, `end_date` (nullable), `is_active`, `note` (nullable); at least one | **200** rule + `materialized` | 404, 409 `ACCOUNT_ARCHIVED`, 409 `CATEGORY_ARCHIVED`, 422 `CATEGORY_KIND_MISMATCH`, 422 (`rule_type`, end before anchor, certainty rule, nulls for required fields) |

## Scheduled occurrences (Milestone 5)

```json
{
  "id": "…",
  "rule_id": "…",
  "account_id": "…",
  "category_id": null,
  "title": "Rent",
  "occurrence_type": "EXPENSE",
  "expected_date": "2026-12-31",
  "expected_amount_inr": "25000.00",
  "certainty": null,
  "status": "PENDING",
  "matched_transaction_id": null,
  "settled_date": null,
  "settled_amount_inr": null,
  "settlement_timezone": null,
  "settled_at": null,
  "settlement_note": null,
  "is_overdue": false,
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

- `is_overdue` = `PENDING` and `expected_date` before today in the profile
  timezone (computed per response, not stored).
- Only a `PENDING` occurrence can be settled or skipped; anything else is
  409 `OCCURRENCE_NOT_PENDING`. Nothing is ever deleted.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/occurrences` (one-off) | `{account_id, title, occurrence_type: EXPENSE\|INCOME, expected_date, expected_amount_inr, certainty? (INCOME only, required), category_id?}` | **201** occurrence (`rule_id: null`) | 404, 409 `ACCOUNT_ARCHIVED`, 409 `CATEGORY_ARCHIVED`, 422 `CATEGORY_KIND_MISMATCH`, 422 `VALIDATION_ERROR` |
| `GET /api/v1/occurrences` | `?from_date`, `?to_date` (inclusive), `?status`, `?occurrence_type`, `?account_id`, `?rule_id`, `?limit=1..200` (default 50), `?offset≥0` | **200** list ordered by `expected_date, id` | 422 (bad enum or id, `from_date > to_date`) |
| `GET /api/v1/occurrences/{occurrence_id}` | | **200** occurrence | 404 |
| `GET /api/v1/occurrences/{occurrence_id}/match-candidates` | | **200** up to 25 candidates, best first | 404, 409 `OCCURRENCE_NOT_PENDING` |
| `POST /api/v1/occurrences/{occurrence_id}/settle-with-transaction` | `{transaction_id}` | **200** occurrence (`SETTLED_WITH_TXN`; `settled_date` / `settled_amount_inr` taken from the transaction) | 404 (occurrence or transaction), 409 `OCCURRENCE_NOT_PENDING`, 409 `TRANSACTION_VOIDED`, 409 `TRANSACTION_ALREADY_MATCHED`, 422 `TRANSACTION_TYPE_MISMATCH` (other type, refund, or transfer leg) |
| `POST /api/v1/occurrences/{occurrence_id}/settle-manual` | `{settled_date, settled_amount_inr, settlement_note?}` (no timezone field: extra fields are 422) | **200** occurrence (`SETTLED_MANUAL_NO_TXN`, `settlement_timezone` = profile timezone) | 404, 409 `OCCURRENCE_NOT_PENDING`, 422 `SETTLEMENT_DATE_IN_FUTURE` (after today in the profile timezone), 422 |
| `POST /api/v1/occurrences/{occurrence_id}/skip` | optional `{settlement_note?}` | **200** occurrence (`SKIPPED`) | 404, 409 `OCCURRENCE_NOT_PENDING` |

### Match candidate

```json
{
  "transaction": { "…": "transaction object (Milestone 4)" },
  "score": 100,
  "band": "HIGH",
  "breakdown": {"amount": 45, "date": 30, "account": 15, "category_title": 10},
  "date_distance_days": 0,
  "amount_difference_inr": "0.00"
}
```

Candidates are non-voided, non-transfer transactions of the occurrence's type
with `txn_date` within ±31 days of `expected_date` that do not already settle
another occurrence. Scoring (`backend/app/domain/reconciliation.py`, pure and
deterministic, integers only):

| Component | Points |
|-----------|--------|
| Amount (vs expected) | exact 45; within ±2% 35; ±5% 25; ±10% 15; else 0 |
| Date distance | 0 days 30; ≤ 2 days 24; ≤ 5 days 16; ≤ 10 days 8; else 0 |
| Account | same account 15 |
| Category + title | same non-null category 6, plus title token overlap 0–4 (`floor(4 × |A∩B| / min(|A|,|B|))` over case-folded alphanumeric tokens of ≥ 2 characters); capped at 10 |

Bands: `HIGH` ≥ 85, `MEDIUM` 60–84, `LOW` 40–59; below 40 is not returned.
Ties sort by smaller date distance, then smaller amount difference, then
transaction id (descending as a string). The score is advisory: the user
always picks the transaction.

Every Milestone 5 route needs a Bearer token (401), runs inside the RLS
transaction, returns 404 for unknown, malformed or another user's ids, and
returns 403 `ACCOUNT_DELETION_IN_PROGRESS` while deletion is pending.

## Savings goals (Milestone 6)

```json
{
  "id": "…",
  "name": "Emergency fund",
  "target_amount_inr": "100000.00",
  "target_date": "2027-03-31",
  "dedicated_account_id": "…",
  "is_archived": false,
  "note": null,
  "planned_total_inr": "15000.00",
  "completed_total_inr": "10000.00",
  "earmarked_total_inr": "25000.00",
  "progress_pct": "25.00",
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

- Totals are computed in SQL with exact decimals: `planned_total_inr` sums
  `PLANNED` allocations, `completed_total_inr` sums `COMPLETED` ones,
  `earmarked_total_inr` is both (`SKIPPED` counts nowhere).
- `progress_pct = earmarked_total_inr × 100 / target_amount_inr`, rounded
  half-up to two decimals, as a decimal string. It is **not capped**: a goal
  can be over-earmarked (`"116.67"`).
- Active goal names are unique per user, ignoring case (database index);
  archiving a goal frees its name. Goals are archived, never deleted.
- A dedicated account must be one of the user's **active** accounts when it is
  set or changed.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/savings-goals` | `{name (1–120, trimmed), target_amount_inr, target_date?, dedicated_account_id?, note? (≤ 280)}` | **201** goal | 404 (account unknown or another user's), 409 `ACCOUNT_ARCHIVED`, 409 `GOAL_NAME_CONFLICT`, 422 |
| `GET /api/v1/savings-goals` | `?include_archived=false` | **200** list ordered by `is_archived`, then `lower(name)`, then id | 422 |
| `GET /api/v1/savings-goals/{goal_id}` | | **200** goal | 404 |
| `PATCH /api/v1/savings-goals/{goal_id}` | any of `name`, `target_amount_inr`, `target_date` (nullable), `dedicated_account_id` (nullable), `is_archived`, `note` (nullable); at least one; `name`, `target_amount_inr` and `is_archived` cannot be null | **200** goal | 404, 409 `ACCOUNT_ARCHIVED`, 409 `GOAL_NAME_CONFLICT` (rename or unarchive into an active name), 422 |

## Savings allocations (Milestone 6)

```json
{
  "id": "…",
  "goal_id": "…",
  "source_account_id": "…",
  "allocation_mode": "EARMARK",
  "allocation_date": "2026-12-20",
  "amount_inr": "10000.00",
  "status": "PLANNED",
  "note": null,
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

- `EARMARK` is the only mode: an allocation is a plan and never moves money
  or creates a transaction. New allocations are `PLANNED`; the status moves
  freely between `PLANNED`, `COMPLETED` and `SKIPPED`. Nothing is deleted.
- An **archived goal freezes its allocations**: adding one or changing one is
  409 `GOAL_ARCHIVED`; listing still works.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/savings-goals/{goal_id}/allocations` | `{allocation_date, amount_inr, allocation_mode?: EARMARK, source_account_id?, note?}` | **201** allocation (`PLANNED`) | 404 (goal or account), 409 `GOAL_ARCHIVED`, 409 `ACCOUNT_ARCHIVED`, 422 (other modes, non-positive or float amount) |
| `GET /api/v1/savings-goals/{goal_id}/allocations` | | **200** list ordered by `allocation_date, id` | 404 |
| `PATCH /api/v1/savings-allocations/{allocation_id}` | any of `allocation_date`, `amount_inr`, `source_account_id` (nullable), `status: PLANNED\|COMPLETED\|SKIPPED`, `note` (nullable); at least one | **200** allocation | 404, 409 `GOAL_ARCHIVED`, 409 `ACCOUNT_ARCHIVED`, 422 |

## CSV import (Milestone 6)

Two steps: **preview** parses and stores every row without creating a
transaction; **commit** turns the chosen `VALID` rows into `POSTED`
transactions, all or nothing.

### `POST /api/v1/imports/csv/preview?account_id=…&filename=…`

- The request **body is the raw file** with `Content-Type: text/csv` (a
  `charset` parameter is allowed). It is not `multipart/form-data`: the
  backend has no multipart dependency. Any other media type is
  **415 `UNSUPPORTED_MEDIA_TYPE`**.
- `account_id` (one of the user's active accounts) and `filename` (1–255
  characters after trimming) are query parameters.
- A body over 2 MiB (2,097,152 bytes) is **413 `CSV_FILE_TOO_LARGE`**,
  decided from `Content-Length` when present and while streaming otherwise,
  before anything is parsed. Authentication and the deletion lockout are
  checked first: a locked-out user gets 403 even for an oversized body.
- The whole file is refused (422, nothing stored) for
  `CSV_INVALID_ENCODING` (not UTF-8; a BOM is fine), `CSV_MALFORMED`,
  `CSV_HEADER_NOT_RECOGNIZED`, `CSV_NO_DATA_ROWS` and `CSV_TOO_MANY_ROWS`
  (over 2,000 data rows). Header aliases, amount and date formats and the
  fingerprint are described in [DATA_MODEL.md](DATA_MODEL.md#csv-import-backendappdomaincsv_importpy).
- Otherwise **201** with the batch and every row. Rows that fail to parse
  are `ERROR` rows with an `error_message`; rows matching a non-voided
  transaction already on the account are `DUPLICATE`.

```json
{
  "id": "…",
  "account_id": "…",
  "filename": "march.csv",
  "file_sha256": "…64 hex…",
  "status": "PREVIEWED",
  "total_rows": 5,
  "valid_rows": 3,
  "duplicate_rows": 1,
  "error_rows": 1,
  "imported_rows": 0,
  "committed_at": null,
  "created_at": "…Z",
  "updated_at": "…Z",
  "rows": [
    {
      "id": "…",
      "row_number": 1,
      "row_fingerprint": "…64 hex…",
      "status": "VALID",
      "parsed_txn_date": "2026-03-01",
      "parsed_txn_type": "EXPENSE",
      "parsed_amount_inr": "1250.50",
      "parsed_merchant_or_title": "UPI/Swiggy",
      "parsed_category_id": "…",
      "error_message": null,
      "created_transaction_id": null
    }
  ]
}
```

`row_number` counts data rows (the header is not counted; blank lines are
skipped).

### `POST /api/v1/imports/csv/{batch_id}/commit`

- Optional body `{skip_row_ids: [uuid, …]}` (at most 2,000; no body = skip
  nothing). Every id must be a row of this batch (**422
  `IMPORT_ROW_NOT_IN_BATCH`**).
- Under row locks, the duplicate check is repeated against the account's
  current non-voided transactions; a `VALID` row that now matches becomes
  `DUPLICATE`. If no `VALID`, non-skipped row is left: **422
  `NO_IMPORTABLE_ROWS`** and nothing changes.
- Otherwise every remaining `VALID` row becomes a `POSTED` transaction with
  `import_batch_id` set, and its row becomes `IMPORTED` with
  `created_transaction_id`. Skipped rows become `SKIPPED`. A category that was
  archived after the preview is dropped (the transaction is uncategorised).
  The batch becomes `COMMITTED` with `committed_at` and refreshed counters.
  **200** with the batch and its rows.
- A second commit is **409 `IMPORT_BATCH_ALREADY_COMMITTED`**; an account
  archived since the preview is **409 `ACCOUNT_ARCHIVED`**. Neither changes
  anything.
- `FAILED` is a valid status in the schema but is never written: a commit
  either succeeds completely or rolls back.

| Method & path | Body / query | Success | Errors |
|---------------|--------------|---------|--------|
| `POST /api/v1/imports/csv/preview` | raw `text/csv` body; `?account_id`, `?filename` | **201** batch with rows | 404 (account), 409 `ACCOUNT_ARCHIVED`, 413 `CSV_FILE_TOO_LARGE`, 415 `UNSUPPORTED_MEDIA_TYPE`, 422 (above, or bad query) |
| `GET /api/v1/imports/csv` | `?limit=1..200` (default 50), `?offset≥0` | **200** batches without rows, newest first (`created_at DESC, id DESC`) | 422 |
| `GET /api/v1/imports/csv/{batch_id}` | | **200** batch with rows (by `row_number`) | 404 |
| `POST /api/v1/imports/csv/{batch_id}/commit` | optional `{skip_row_ids}` | **200** batch with rows | 404, 409 `IMPORT_BATCH_ALREADY_COMMITTED`, 409 `ACCOUNT_ARCHIVED`, 422 `IMPORT_ROW_NOT_IN_BATCH`, 422 `NO_IMPORTABLE_ROWS`, 422 |

Every Milestone 6 route needs a Bearer token (401), runs inside the RLS
transaction, returns 404 for unknown, malformed or another user's ids, and
returns 403 `ACCOUNT_DELETION_IN_PROGRESS` while deletion is pending.

## Safe-to-Spend (Milestone 7)

### `GET /api/v1/sts`

Read-only. Needs a Bearer token (**401**), runs inside the RLS transaction,
and returns **403 `ACCOUNT_DELETION_IN_PROGRESS`** while deletion is pending
(checked before the query parameters). The rules are in
[FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-7-cash-flow-projection-safe-to-spend-and-the-horizon-cliff).

| Query parameter | Values | Default |
|-----------------|--------|---------|
| `horizon_days` | integer `1..365` | profile `default_horizon_days` |
| `income_certainty` | `CONFIRMED_ONLY` or `INCLUDE_ESTIMATED` | profile `default_income_certainty` |
| `safety_buffer_inr` | non-negative decimal string, at most 2 places (`"2500"`, `"2500.50"`) | profile `safety_buffer_inr` |

Out-of-range or malformed values (`horizon_days=0` or `366`, an unknown
certainty, a negative, 3-decimal, exponent or `NaN` buffer) and **unknown
parameters** are **422 `VALIDATION_ERROR`**.

**200** response. Every amount is a two-decimal string; projected amounts are
sums, so they may be negative and are not bounded by `NUMERIC(14,2)`
(pattern `^-?\d+\.\d{2}$`). `as_of` is UTC (`...Z`); dates are
`YYYY-MM-DD`.

| Field | Meaning |
|-------|---------|
| `as_of`, `d0`, `timezone` | Service clock, its local date, the profile timezone |
| `horizon_days`, `income_certainty`, `safety_buffer_inr` | The parameters actually used (query or profile) |
| `includes_estimated_income` | `true` in the `INCLUDE_ESTIMATED` scenario |
| `safe_to_spend_inr` | `max(0, min_unencumbered_balance_inr - safety_buffer_inr)` |
| `current_liquid_balance_inr` | L on `d0`: replayed balances of the active accounts |
| `current_unencumbered_balance_inr` | `current_liquid_balance_inr - total_earmarked_inr` |
| `total_earmarked_inr` | Earmarks dated on or before `d0` (`E_cum(d0)`) |
| `earmarked_through_horizon_inr` | `E_cum(d0 + horizon_days)` (addition to the brief) |
| `min_liquid_balance_inr`, `min_liquid_balance_date` | Lowest L trough in the horizon and its first date |
| `min_unencumbered_balance_inr`, `binding_trough_date` | Lowest U trough in the horizon and its first date |
| `binding_drivers[]` | Up to 5 of `{kind, source_id, account_id, title, date, amount_inr, is_overdue}`; `kind` is `SCHEDULED_EXPENSE`, `FUTURE_TRANSACTION`, `MANUAL_SETTLEMENT` or `EARMARK` (`account_id` null) |
| `horizon_cliff` | `{triggered, lookahead_days, lookahead_start_date, lookahead_end_date, lookahead_min_unencumbered_inr, cliff_date, projected_unencumbered_after_sts_inr, cliff_safe_sts_inr}`; `cliff_date` is null unless triggered |
| `account_summaries[]` | Per active account, by name: `{account_id, name, account_type, current_liquid_balance_inr, freshness_status, snapshot_age_days, missing_snapshot, anchor_snapshot_id, min_projected_liquid_balance_inr, min_balance_date, has_account_shortfall, ambiguous_same_day_txn_ids}` |
| `warnings_summary` | The nine counts listed in FINANCIAL_RULES §7 |
| `daily_curve[]` | `d0 .. d0 + horizon_days` (`horizon_days + 1` points) |
| `lookahead_curve[]` | The 7 cliff-lookahead points after the horizon (up to day 372) |

Each curve point: `{date, opening_liquid_inr, outflows_inr, inflows_inr,
trough_liquid_inr, closing_liquid_inr, earmarked_cumulative_inr,
trough_unencumbered_inr, closing_unencumbered_inr, same_day_collision}`.

Another user's data never appears: a user with no accounts gets zero
balances, empty lists and an all-zero curve.

## Purchase Impact Simulator (Milestone 8)

Six routes under `/api/v1/simulator`, each with `CurrentUser` + `RlsSession` +
`ActiveProfile`: Bearer token (**401**), the RLS transaction, and **403
`ACCOUNT_DELETION_IN_PROGRESS`** while deletion is pending. Request bodies
reject unknown fields (**422**). The rules are in
[FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-8-purchase-impact-simulator-cash-now-delayed-purchase-hypothetical-emi).
Evaluating is **read-only**: no route below writes a ledger row; only
`POST /simulator/scenarios` and `…/archive` write, and only to
`app.purchase_scenarios`.

### Simulation request

| Field | Values | Default |
|-------|--------|---------|
| `purchase_amount_inr` | positive money string, at most 2 places | required |
| `target_date` | `YYYY-MM-DD` (2000-01-01..2999-12-31) within `d0 .. d0 + horizon_days` | required |
| `horizon_days` | integer `1..365` (JSON integer only, `"30"` is 422) | profile `default_horizon_days` |
| `income_certainty` | `CONFIRMED_ONLY` or `INCLUDE_ESTIMATED` | profile `default_income_certainty` |
| `emi` | EMI terms object, or `null` / omitted for cash only | `null` |

EMI terms: `mode` (`REDUCING_BALANCE`, `FLAT_RATE`, `NO_COST_EMI`),
`tenure_months` (JSON integer `1..120`), `annual_interest_rate_pct` (`0..100`,
at most 3 places, a plain decimal string such as `"15.5"` or a JSON integer;
JSON floats, booleans, exponents and `NaN` are 422), `down_payment_inr`
(non-negative money, **below** `purchase_amount_inr`, default `"0.00"`),
`processing_fee_inr` (non-negative money, default `"0.00"`),
`apply_gst_on_interest` (boolean, default `false`).

The safety buffer is always the profile's (no override).

### `POST /api/v1/simulator/evaluate`

Stateless. **200** with the simulation response below (`scenario_id: null`).
**422 `VALIDATION_ERROR`** for any invalid field (including a down payment at
or above the price); **422 `TARGET_DATE_OUT_OF_RANGE`** when `target_date` is
before `d0` or after `d0 + horizon_days` (the message names both dates).

### Simulation response

Amounts are two-decimal strings; projected amounts may be negative and are
not bounded by `NUMERIC(14,2)` (`^-?\d+\.\d{2}$`). `as_of` is UTC (`...Z`).

| Field | Meaning |
|-------|---------|
| `scenario_id` | The saved scenario evaluated, or `null` |
| `as_of`, `d0`, `timezone` | Service clock, its local date, the profile timezone |
| `horizon_days`, `horizon_end_date`, `lookahead_end_date` | The window: `d0 + horizon_days` and `d0 + min(horizon_days + 7, 372)` |
| `income_certainty`, `includes_estimated_income`, `safety_buffer_inr` | The parameters used |
| `purchase_amount_inr`, `target_date` | Echo of the purchase |
| `baseline` | Outcome without the purchase, plus `safe_to_spend_inr` and `has_shortfall` |
| `cash_now` | Outcome of paying on `target_date`, plus `purchase_date`, `post_purchase_sts_inr`, `causes_shortfall` |
| `delayed_purchase` | `{requested_date, earliest_safe_date, delay_days, impact}`; the last three are `null` when no day within the horizon is safe; `impact` has the `cash_now` shape |
| `emi` | `null` without terms; else `{terms, loan, liquidity}` |

Every outcome has `min_liquid_balance_inr`, `min_liquid_balance_date`,
`min_unencumbered_balance_inr`, `binding_trough_date`, `breaches_buffer`,
`horizon_cliff` (the Milestone 7 object), `status` (`SAFE`, `CLIFF_WARNING`,
`BREACHES_BUFFER` or `SHORTFALL`), `daily_curve[]` (`horizon_days + 1`
points) and `lookahead_curve[]` (7 points); each point is `{date,
trough_liquid_inr, trough_unencumbered_inr, same_day_collision}`.

- `emi.terms`: the terms used (rate rendered with exactly 3 places, `"15.000"`).
- `emi.loan` (the **full** loan, over its whole tenure):
  `financed_principal_inr`, `subvention_discount_inr`,
  `monthly_installment_inr`, `installment_count`, `first_due_date`,
  `last_due_date`, `total_installments_inr`, `total_interest_inr`,
  `total_gst_inr`, `total_outlay_inr`, `extra_cost_over_cash_inr` and
  `schedule[]` of `{number, due_date, window, opening_principal_inr,
  principal_inr, interest_inr, installment_inr, gst_inr, total_payment_inr,
  closing_principal_inr}`; `window` is `HORIZON`, `LOOKAHEAD` or `BEYOND`.
- `emi.liquidity` (the **bounded** impact): an outcome plus
  `upfront_outflow_inr` (down payment + fee), `installments_in_horizon_count`,
  `installments_in_lookahead_count`, `installments_beyond_window_count`,
  `post_emi_sts_inr` and `causes_shortfall`.

### Saved scenarios

Scenario object: `{id, title, purchase_amount_inr, target_date, horizon_days,
income_certainty, emi, notes, is_archived, created_at, updated_at}` (`emi` is
the terms object with every field, or `null`; timestamps UTC `...Z`).

| Route | Behaviour |
|-------|-----------|
| `GET /api/v1/simulator/scenarios?include_archived=false` | **200**, the caller's scenarios, newest first (`created_at DESC, id DESC`); archived ones only with `include_archived=true` |
| `POST /api/v1/simulator/scenarios` | **201** with the scenario. Body: the simulation request plus `title` (trimmed, 1..160) and optional `notes` (trimmed, at most 2,000; blank → `null`). Omitted `horizon_days` / `income_certainty` are resolved from the profile now and stored. **422 `TARGET_DATE_OUT_OF_RANGE`** if the date is outside the window at save time |
| `GET /api/v1/simulator/scenarios/{id}` | **200** with the scenario; **404 `NOT_FOUND`** for another user's id, an unknown id or a malformed id |
| `POST /api/v1/simulator/scenarios/{id}/evaluate` | **200** simulation response with `scenario_id` set: the stored inputs against today's `d0`, the current ledger and the profile's current buffer. Archived scenarios can be evaluated. **422 `TARGET_DATE_OUT_OF_RANGE`** once the stored date has left the window; **404** as above |
| `POST /api/v1/simulator/scenarios/{id}/archive` | **200** with the archived scenario; idempotent (archiving again returns it unchanged); **404** as above |

There is no `DELETE`: the API role has no `DELETE` privilege on
`app.purchase_scenarios`.

## Financial Early Warning Alerts (Milestone 9)

### `GET /api/v1/alerts`

Read-only and computed on every request (nothing is stored; there is no
dismiss route). Needs a Bearer token (**401**), runs inside the RLS
transaction, and returns **403 `ACCOUNT_DELETION_IN_PROGRESS`** while deletion
is pending (checked before the query parameters). The rules are in
[FINANCIAL_RULES.md](FINANCIAL_RULES.md#milestone-9-financial-early-warning-alerts).

| Query parameter | Values | Default |
|-----------------|--------|---------|
| `horizon_days` | integer `1..365` | profile `default_horizon_days` |
| `income_certainty` | `CONFIRMED_ONLY` or `INCLUDE_ESTIMATED` | profile `default_income_certainty` |
| `severity` | `CRITICAL`, `WARNING` or `INFO` (exact case) | no filter |
| `category` | one of the ten categories below | no filter |

Out-of-range or malformed values (`horizon_days=0` or `366`, an unknown
certainty, `severity=critical`, an unknown category) and **unknown
parameters**, including `safety_buffer_inr` (the buffer always comes from the
profile), are **422 `VALIDATION_ERROR`**.

**200** response. Every amount is a two-decimal string (pattern
`^-?\d+\.\d{2}$`); `as_of` is UTC (`...Z`); dates are `YYYY-MM-DD`.

| Field | Meaning |
|-------|---------|
| `as_of`, `d0`, `timezone` | Service clock, its local date, the profile timezone |
| `horizon_days`, `horizon_end_date` | The horizon used and its last day (`d0 + horizon_days`) |
| `income_certainty`, `includes_estimated_income` | The certainty used; `true` in the `INCLUDE_ESTIMATED` scenario |
| `safety_buffer_inr` | The profile's buffer |
| `severity_filter`, `category_filter` | The filters applied, or `null` |
| `summary` | `{total_count, critical_count, warning_count, info_count, by_category}` over **every** alert, before the filters; `by_category` holds all ten categories in rank order, zeros included |
| `filtered_count` | Length of `alerts` |
| `alerts[]` | The alerts that pass the filters, in the documented order |

Alert object: `{alert_key, category, severity, title, explanation,
action_hint, relevant_date, amount_inr, evidence}`. `category` is one of
`SHORTFALL`, `BUFFER_BREACH`, `HORIZON_CLIFF`, `ACCOUNT_SHORTFALL`,
`SAME_DAY_COLLISION`, `STALE_SNAPSHOT`, `OVERDUE_BILL`, `OVERDUE_INCOME`,
`POTENTIAL_DOUBLE_COUNT`, `BUDGET_PACE`; `relevant_date` and `amount_inr`
(never negative) may be `null`.

Evidence item: `{key, kind, value}`. `kind` says how to read `value`: `INR`
and `PERCENT` are two-decimal strings (`"-1250.00"`, `"82.50"`), `DATE` is
`YYYY-MM-DD`, `MONTH` is `YYYY-MM`, `INT` a JSON integer, `BOOL` a JSON
boolean, `TEXT` a string and `ID` a UUID string. Any value may be `null` (for
example the age of a snapshot that does not exist).

Another user's data never appears: each user sees only alerts computed from
their own accounts, occurrences, budgets and transactions.

## Idempotency keys (Milestone 10)

### `Idempotency-Key` request header

Optional on nine high-value writes. **Without the header every route behaves
exactly as in Milestones 1-9.**

| Route | Success |
|-------|---------|
| `POST /api/v1/transactions` | 201 |
| `POST /api/v1/transactions/{transaction_id}/void` | 200 |
| `POST /api/v1/transfers` | 201 |
| `POST /api/v1/transfers/{transfer_id}/void` | 200 |
| `POST /api/v1/accounts/{account_id}/snapshots` | 201 |
| `POST /api/v1/imports/csv/{batch_id}/commit` | 200 |
| `POST /api/v1/occurrences/{occurrence_id}/settle-with-transaction` | 200 |
| `POST /api/v1/occurrences/{occurrence_id}/settle-manual` | 200 |
| `POST /api/v1/simulator/scenarios` | 201 |

A key is **1-128 printable, non-whitespace ASCII characters** (`0x21-0x7E`),
kept exactly as sent; anything else (empty, too long, a space, a tab,
non-ASCII) is **422 `INVALID_IDEMPOTENCY_KEY`** and nothing is written. The
order of checks is: 401, then **403 `ACCOUNT_DELETION_IN_PROGRESS`**, then the
key, then the body (422 `VALIDATION_ERROR`, before any claim). CORS allows
the `Idempotency-Key` request header and exposes `Idempotency-Replayed`.

A key is scoped to the user, the method and the route template: the same key
on another route, or from another user, is a different key. A stored result
is kept for **24 hours**.

The **request hash** is the SHA-256 hex digest of the canonical JSON (keys
sorted, no whitespace) of `{method, route_template, path_params, body}`:
`route_template` is the full template (`/api/v1/transactions/{transaction_id}/void`),
UUID path parameters are in canonical lower-case form, and `body` is the
validated request body as JSON (`null` when there is none). Key order and
equivalent spellings that validate to the same value (`"250.0"` and
`"250.00"`) therefore hash alike.

### Fenced two-transaction protocol ([ADR-0009](decisions/ADR-0009.md))

**T1 (claim, committed on its own RLS-bound session).** `INSERT … ON
CONFLICT DO NOTHING` a row with a fresh `claim_token`, `IN_PROGRESS`,
`locked_until = now() + 60 s` and `expires_at = now() + 24 h`. If the key
exists, `SELECT … FOR UPDATE NOWAIT` it:

| Existing row | Same request hash | Other request hash |
|--------------|-------------------|--------------------|
| Locked by another transaction (SQLSTATE 55P03) | **409 `IDEMPOTENCY_CONFLICT`** | 409 `IDEMPOTENCY_CONFLICT` |
| `COMPLETED`, unexpired | **replay**: the stored status and body, plus `Idempotency-Replayed: true` | **422 `IDEMPOTENCY_KEY_REUSED`** |
| `IN_PROGRESS`, lease active | **409 `IDEMPOTENCY_CONFLICT`** | **422 `IDEMPOTENCY_KEY_REUSED`** |
| Expired (`expires_at <= now()`), or `IN_PROGRESS` with a stale lease | re-claimed: new token, new hash, new lease and expiry, response cleared | re-claimed the same way |

**T2 (the request's own transaction).** The business write and its audit
event, then the fenced completion `UPDATE … SET status = 'COMPLETED',
response_status, response_body, completed_at WHERE id = :id AND claim_token =
:token AND status = 'IN_PROGRESS'`. If it updates anything but one row,
another request re-claimed the key: T2 rolls back (the business write and
its audit event with it) and the response is **409
`IDEMPOTENCY_CLAIM_LOST`**. The guard trigger enforces the same fence in the
database (SQLSTATE `FDE03`).

If the business write fails (any 4xx or 5xx), T2 rolls back, nothing is
stored and the lease is released at once (`locked_until = now()`, best
effort in its own transaction), so a corrected retry with the same key can
re-claim it immediately. Error responses are never stored or replayed. If T2
fails at `COMMIT` after a successful completion update, the lease is not
released and simply expires after 60 seconds.

A replay returns exactly the first response's status and JSON body; the
only difference is the `Idempotency-Replayed: true` header (and a new
`X-Request-ID`). A first response never carries `Idempotency-Replayed`.

| HTTP | `code` | When |
|------|--------|------|
| 409 | `IDEMPOTENCY_CONFLICT` | The key is in use by a request still in progress, or its row is locked right now |
| 409 | `IDEMPOTENCY_CLAIM_LOST` | The claim was taken over before completion; nothing was written |
| 422 | `IDEMPOTENCY_KEY_REUSED` | The key was used with a different request |
| 422 | `INVALID_IDEMPOTENCY_KEY` | The header is not 1-128 printable non-whitespace ASCII characters |

## Audit events (Milestone 10)

Every state change below writes one row to `app.audit_events` **in the same
database transaction** as the change, so an event exists only for a change
that was committed. Metadata holds sanitized facts only (see
[DATA_MODEL.md](DATA_MODEL.md#appaudit_events-append-only) for the keys of
each event).

`transaction.created`, `transaction.voided`, `transfer.created`,
`transfer.voided`, `snapshot.created`, `csv_import.committed`,
`occurrence.settled_with_txn`, `occurrence.settled_manual`,
`occurrence.skipped`, `savings_goal.created`, `savings_goal.archived` (a
`PATCH` that sets `is_archived: true` on an active goal),
`savings_allocation.created`, `purchase_scenario.created`,
`purchase_scenario.archived` (only when it was not archived already).

### `GET /api/v1/audit-events`

Read-only. Needs a Bearer token (**401**), runs inside the RLS transaction
(each user sees only their own events) and returns **403
`ACCOUNT_DELETION_IN_PROGRESS`** while deletion is pending.

| Query parameter | Values | Default |
|-----------------|--------|---------|
| `event_type` | one of the 14 event types above | no filter |
| `entity_type` | `balance_snapshot`, `csv_import_batch`, `purchase_scenario`, `savings_allocation`, `savings_goal`, `scheduled_occurrence`, `transaction`, `transfer` | no filter |
| `limit` | integer `1..100` | 50 |
| `offset` | integer `>= 0` | 0 |

Unknown parameters and out-of-range or unknown values are **422
`VALIDATION_ERROR`**.

**200** response: `{items, total_count, limit, offset}`, newest first
(`created_at DESC, id DESC`); `total_count` counts every matching event
before paging. Item: `{id, event_type, entity_type, entity_id, request_id,
idempotency_key, metadata, created_at}`; `created_at` is UTC (`...Z`),
`metadata` a flat object whose values are strings (ids, ISO dates,
two-decimal amounts, status codes), integers (counts), booleans or `null`.

## Account deletion (Milestone 11)

Three-step deletion per [ADR-0009](decisions/ADR-0009.md); the table, state
machine and routines are in
[DATA_MODEL.md](DATA_MODEL.md#milestone-11-table-revision-0009_account_deletion_requests).
The API only records the request. Neither route depends on the active-profile
check, and neither takes an `Idempotency-Key` (a repeat is already a 409).

**Lockout.** `get_active_profile` first looks for *any* row of the caller in
`app.account_deletion_requests` (inside the caller's RLS transaction). If one
exists, every protected route (including the keyed writes of Milestone 10,
before a key is claimed) answers **403 `ACCOUNT_DELETION_IN_PROGRESS`**, and
no profile is provisioned, so a still-valid token of a purged user cannot
re-create an empty account. Only `GET /api/v1/me/deletion` keeps working.

### `POST /api/v1/me/deletion`

Body (`extra="forbid"`): `{"confirm_phrase": "DELETE"}`, exactly that
string (case-sensitive, no spaces).

| Status | When |
|--------|------|
| **202** | A `PENDING_AUTH_DELETION` request was created (and `user_profiles.deletion_requested_at` set if the profile exists). Body as in `GET` below |
| 401 | Missing or invalid token |
| 403 `ACCOUNT_DELETION_IN_PROGRESS` | The account is already deleted (`COMPLETED`) |
| 409 `DELETION_ALREADY_REQUESTED` | A request is already `PENDING_AUTH_DELETION`, `AUTH_DELETED` or `FAILED` (also when two requests race: the partial unique index decides) |
| 422 `VALIDATION_ERROR` | No body, a wrong phrase or an unknown field |

### `GET /api/v1/me/deletion`

**200**: `{"deletion_request": null}` when deletion was never requested,
otherwise the latest request:

```json
{
  "deletion_request": {
    "id": "6f1c…",
    "status": "AUTH_DELETED",
    "requested_at": "2026-12-21T10:00:00Z",
    "auth_deleted_at": "2026-12-21T10:00:05Z",
    "completed_at": null,
    "failed_at": null,
    "failure_stage": null,
    "attempt_count": 1
  }
}
```

`status` is `PENDING_AUTH_DELETION`, `AUTH_DELETED`, `FAILED` or `COMPLETED`;
timestamps are UTC (`...Z`). `last_error`, `operator_reason`, the requeue
fields and the lease are **never** returned. Errors: 401 only.

### Deletion worker (`backend/app/workers/account_deletion.py`)

Not an HTTP API: a separate process, `uv run python -m
app.workers.account_deletion [--once]`.

| Setting | Use |
|---------|-----|
| `WORKER_DATABASE_URL` | `fde_deletion_worker` (no table privileges; `EXECUTE` on the three worker routines only) |
| `SUPABASE_URL` | `DELETE {SUPABASE_URL}/auth/v1/admin/users/{user_id}` |
| `SUPABASE_SERVICE_ROLE_KEY` | sent as `apikey` and `Authorization: Bearer`; read only by `WorkerSettings`, never by the API's `Settings` |
| `DELETION_WORKER_LEASE_SECONDS` | 60 (10–3600) |
| `DELETION_WORKER_POLL_SECONDS` | 10 (1–3600) |

Each job runs in short transactions: **Step 1** `claim_deletion_job` commits
the lease; **Step 2** (for `PENDING_AUTH_DELETION`) calls the Auth admin
delete outside any transaction, then `record_auth_deletion_result` with the
HTTP status (`200`/`204`/`404` → `AUTH_DELETED`; any other status, a transport
error or a client exception → `FAILED`), passing at most a short error code
from the response body (never the body itself); **Step 3** (for
`AUTH_DELETED`, claimed again at once) calls `execute_user_purge`: `COMPLETED`,
or `AUTH_DELETED` with a backoff for a direct Step 3 retry. A lost lease or a
database error is logged with its SQLSTATE only; the job becomes claimable
again when the lease expires. Logs never contain tokens, keys or URLs.

**Operator requeue** (`OPERATOR_DATABASE_URL`, `fde_deletion_operator`):
`SELECT app.requeue_failed_deletion(<request id>, '<reason, 10+ characters>')`
moves a `FAILED` request back to `PENDING_AUTH_DELETION` at most 3 times, at
least 5 minutes after the failure.

## API hardening (Milestone 12)

### Rate limiting

An in-process sliding-window limiter (no Redis). Counters are per API process and per caller:
`user:<id>` when the Bearer token **verifies** (locally, against the cached JWKS), otherwise
`ip:<client address>`; so a forged `sub` can neither dodge nor trigger anyone else's limit.
A refused request is answered before any route, authentication or database work.

| Tier | Requests | Default per 60 s |
|------|----------|------------------|
| `deletion` | `POST /api/v1/me/deletion` | 3 (`RATE_LIMIT_DELETION`) |
| `write_heavy` | `POST /imports/csv/preview`, `POST /imports/csv/{id}/commit`, `POST /simulator/evaluate`, `POST /simulator/scenarios`, `POST /simulator/scenarios/{id}/evaluate` | 20 (`RATE_LIMIT_WRITE_HEAVY`) |
| `general` | every other `/api/v1` request | 300 (`RATE_LIMIT_GENERAL`) |
| not limited | `GET /api/v1/health`, CORS preflights (`OPTIONS`), anything outside `/api/v1` | |

Window: `RATE_LIMIT_WINDOW_SECONDS` (default 60). `RATE_LIMIT_ENABLED=false` switches the limiter off.

**429** (standard envelope; `details` is `{"retry_after_seconds": n}`):

```json
{"error": {"code": "RATE_LIMITED", "message": "Too many requests. Please retry later.",
           "details": {"retry_after_seconds": 12}, "request_id": "..."}}
```

with `Retry-After: <integer seconds, at least 1>` (exposed to browsers through CORS), `X-Request-ID`, the CORS
headers and the security headers below.

### Response headers

Every response (errors, 429s, preflights, non-API paths) carries `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`. Every response under `/api/v1/` also carries
`Cache-Control: no-store`, so financial payloads are never cached by browsers or intermediaries.
