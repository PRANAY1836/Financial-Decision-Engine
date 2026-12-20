# Financial Rules

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Milestone 1

At Milestone 1 no financial calculation logic existed. The only money-related
code was display formatting:

- `frontend/src/lib/formatters.ts` → `formatINR(amount)` uses
  `Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })` with
  exactly two decimals, for example `125000.50 → ₹1,25,000.50`. It is display
  only and rejects non-finite input.

## Rules

*Pending transcription from frozen v1.3* (calculation, rounding and
precision rules; AT-xx references). The Milestone 7 section below records the
rules **as implemented from the Milestone 7 brief**; confirm them against the
frozen text once it is in `docs/architecture/` (PROJECT_STATUS open item 15).

## Milestone 7: cash-flow projection, Safe-to-Spend and the Horizon Cliff

Code: `backend/app/domain/cashflow.py` (curves), `backend/app/domain/sts.py`
(STS, cliff, warnings), `backend/app/domain/snapshot_rules.py` (anchor and
freshness). Pure and deterministic: no I/O, no clock, no AI, no floats. Every
amount is a `Decimal` with two places; sums are exact and nothing is rounded.
The same inputs always give the same output, whatever their order.

### Inputs and `d0`

- `as_of` is the service clock (an aware UTC instant); `d0` is its local date
  in the profile timezone.
- Only **active** (non-archived) accounts take part. Transactions,
  occurrences and snapshots on archived accounts are ignored entirely.
- Parameters: `horizon_days` 1–365 (default: the profile's
  `default_horizon_days`), income certainty `CONFIRMED_ONLY` or
  `INCLUDE_ESTIMATED` (default: the profile's), safety buffer ≥ 0 (default:
  the profile's `safety_buffer_inr`).

### 1. Anchor and replay up to `d0` (ADR-0001, ADR-0004, ADR-0009)

Per active account:

| Step | Rule |
|------|------|
| Anchor | Latest snapshot with `normalized_effective_at <= as_of`, ordered by `(normalized_effective_at, cutoff_rank, created_at, id)` descending. None → start at `0.00`, `missing_snapshot = true`, freshness `MISSING` |
| Freshness | Anchor age `< 7` days `FRESH`, `< 30` days `WARNING`, otherwise `CRITICAL` (ADR-0005) |
| Explicit decision | A `snapshot_transaction_decisions` row for `(anchor, transaction)` always wins: `INCLUDED_IN_SNAPSHOT` → already in the balance (skip); `EXCLUDED_FROM_SNAPSHOT` → apply. Decisions recorded against an older snapshot are ignored |
| Date rule (no decision) | `txn_date < snapshot_date` skip; `txn_date > snapshot_date` apply; same day: `START_OF_DAY` apply, `END_OF_DAY` skip, `AS_OF_TIMESTAMP` apply iff `txn_time_at > normalized_effective_at` |
| Ambiguous | Same day, `AS_OF_TIMESTAMP`, no `txn_time_at`: left out (it may already be in the snapshot) and its id reported in `ambiguous_same_day_txn_ids` |
| Pending asymmetry | `POSTED`: `DEBIT` −, `CREDIT` +. `PENDING`: a `DEBIT` counts at once (conservative); a `PENDING` credit counts only once `POSTED`. `VOIDED`: never |
| Where it lands | Applied transactions dated on or before `d0` form the current balance; later (future-dated) ones are projected flows on their `txn_date`, with the same asymmetry |
| Manual settlement | Each `SETTLED_MANUAL_NO_TXN` occurrence adds one synthetic event (`EXPENSE` −, `INCOME` +, `settled_amount_inr`) unless the anchor covers it. It counts when there is no anchor, when `settled_date > snapshot_date`, or when `settled_date == snapshot_date` under `START_OF_DAY`. Because settling requires `settled_date <= d0`, it lands in the current balance |

### 2. Scheduled occurrences (ADR-0004, ADR-0005)

- Only `PENDING` occurrences are projected (`SKIPPED`, `SETTLED_WITH_TXN` and
  `SETTLED_MANUAL_NO_TXN` never double-count; the manual settlement is the
  synthetic event above).
- `EXPENSE` on `expected_date`. **Overdue** (`expected_date < d0`) rolls onto
  `d0`, without limit; it is counted, and when more than 30 days late it is
  also counted as *severely* overdue (exactly 30 days is not severe).
- `INCOME` on `expected_date` when its certainty is included:
  `CONFIRMED_ONLY` → `CONFIRMED` only; `INCLUDE_ESTIMATED` → `CONFIRMED` and
  `ESTIMATED`, and the response says `includes_estimated_income = true`.
- **Overdue income is never added** (it did not arrive). Every overdue
  `PENDING` income is counted, whatever its certainty.

### 3. Daily curves L and U (ADR-0002, ADR-0003, ADR-0006)

For each day `d` from `d0` to `d0 + lookahead_end_day`, where
`lookahead_end_day = min(horizon_days + 7, 372)`:

```
opening_liquid(d0)   = sum of the active accounts' current balances
opening_liquid(d)    = closing_liquid(d - 1)
trough_liquid(d)     = opening_liquid(d) - outflows(d)          # outflows first
closing_liquid(d)    = trough_liquid(d) + inflows(d)
E_cum(d)             = sum of EARMARK allocations (PLANNED or COMPLETED) on
                       non-archived goals with allocation_date <= d
trough_unencumbered  = trough_liquid - E_cum
closing_unencumbered = closing_liquid - E_cum
same_day_collision   = outflows > 0 and inflows > 0
                       and trough_unencumbered < buffer <= closing_unencumbered
```

- Earmarks never move cash: they lower `U`, never `L`. Earmarks dated before
  `d0` are already in `E_cum(d0)`.
- Transfers between the user's own active accounts are neutral in the
  aggregate: for future-dated transfer legs only each day's **net** transfer
  effect enters the aggregate (a transfer to an archived account is an
  outflow). Per account, legs are ordinary outflows and inflows.
- Items dated after `d0 + lookahead_end_day` are ignored.

### 4. Per-account projection

Over `d0 .. d0 + horizon_days`, with the same outflows-before-inflows rule:
`min_projected_liquid_balance_inr` (lowest intraday trough), its earliest
date, and `has_account_shortfall = minimum < 0`. A shortfall on one account is
reported even when the aggregate stays positive.

### 5. Safe-to-Spend (ADR-0003)

```
min_unencumbered    = min(trough_unencumbered(d)) for d in d0 .. d0 + horizon_days
binding_trough_date = earliest d reaching it
safe_to_spend       = max(0.00, min_unencumbered - safety_buffer)
```

`binding_drivers`: scheduled expenses (overdue ones on `d0`), future-dated
debits, manual settlements dated after `d0` (rare) and earmarks dated on or
before `binding_trough_date`; at most 5, largest first (ties: date, kind,
id). Transfer legs are never drivers.

### 6. Evidence-based Horizon Cliff (ADR-0003)

Over the lookahead `d0 + horizon_days + 1 .. d0 + min(horizon_days + 7, 372)`
(always 7 days, because the horizon is at most 365):

```
lookahead_min_u        = min(trough_unencumbered(d)) over the lookahead
projected_u_after_sts  = lookahead_min_u - safe_to_spend
triggered              = lookahead_min_u < min_unencumbered
                         and projected_u_after_sts < safety_buffer
cliff_date             = earliest lookahead day reaching lookahead_min_u (when triggered; else null)
cliff_safe_sts         = max(0.00, min(min_unencumbered, lookahead_min_u) - safety_buffer)
```

**Why both conditions.** Spending `safe_to_spend` today lowers every later day
by the same amount. When the horizon is healthy (`min_unencumbered >= buffer`)
the second condition is equivalent to the first, so the cliff fires exactly
when something just past the horizon is worse than anything inside it. When
the horizon already breaches the buffer (STS = 0), the literal
`projected_u_after_sts < buffer` alone would fire whenever the lookahead is
also below the buffer, repeating the breach STS = 0 already reports; the
first condition keeps the cliff for a *new, deeper* trough past the horizon.
Both branches are unit-tested. When not triggered, `cliff_safe_sts` equals
`safe_to_spend`.

### 7. Warnings summary

Counts only (an alerts inbox with dismissals is Milestone 8+):
`missing_snapshot_count`, `stale_warning_count` (`WARNING`),
`stale_critical_count` (`CRITICAL`), `overdue_expense_count`,
`severely_overdue_expense_count`, `overdue_income_count`,
`same_day_collision_count` (horizon days only),
`ambiguous_same_day_txn_count`, `account_shortfall_count`.

### Display

The Overview chart converts the decimal strings to numbers only to place
points on screen; every label, tooltip and table cell shows the exact string
through `formatINR`. The client does no financial arithmetic.
