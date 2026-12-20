# API Contracts

> **Provenance:** Written in Milestone 1, extended in Milestones 2, 3 and 4. The endpoints below are implemented and covered by tests.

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
| 403 | `ACCOUNT_DELETION_IN_PROGRESS` | The caller's `deletion_requested_at` is set (every authenticated route) |
| 404 | `NOT_FOUND` | Unknown route; also an account or category id that does not exist, belongs to another user, or is not a UUID. Another user's resource is **never** a 403 |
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
  "created_at": "…Z",
  "updated_at": "…Z"
}
```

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
