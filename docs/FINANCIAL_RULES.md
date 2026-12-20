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
precision rules; AT-xx references). The Milestone 7 and Milestone 8 sections
below record the rules **as implemented from the Milestone 7 and 8 briefs**;
confirm them against the frozen text once it is in `docs/architecture/`
(PROJECT_STATUS open items 15 and 20).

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

Counts only (the explainable alerts of Milestone 9 are
[below](#milestone-9-financial-early-warning-alerts)):
`missing_snapshot_count`, `stale_warning_count` (`WARNING`),
`stale_critical_count` (`CRITICAL`), `overdue_expense_count`,
`severely_overdue_expense_count`, `overdue_income_count`,
`same_day_collision_count` (horizon days only),
`ambiguous_same_day_txn_count`, `account_shortfall_count`.

### Display

The Overview chart converts the decimal strings to numbers only to place
points on screen; every label, tooltip and table cell shows the exact string
through `formatINR`. The client does no financial arithmetic.

## Milestone 8: Purchase Impact Simulator (Cash Now, Delayed Purchase, Hypothetical EMI)

Code: `backend/app/domain/emi.py` (EMI schedules) and
`backend/app/domain/simulator.py` (the three plans), on top of the Milestone 7
engine. Pure and deterministic: no I/O, no clock, no AI, no floats. A
simulation is **read-only**: it never writes a transaction, occurrence,
allocation or any other ledger row (proven by
`test_m8_simulator_api.py::test_evaluating_writes_nothing`).

### 1. EMI schedules (ADR-0010)

Inputs: `purchase_amount > 0`; `0 <= down_payment < purchase_amount`;
`processing_fee >= 0` (all whole paise); `tenure_months` `n` in `1..120`;
`annual_interest_rate_pct` in `0..100` with at most 3 decimals, monthly rate
`r = pct / 1200`; `apply_gst_on_interest`. The amount to finance is
`F = purchase_amount - down_payment`. Every amount is rounded `ROUND_HALF_UP`
to `0.01`, and the last instalment is reconciled so the principal repaid
equals the financed principal **exactly**.

| Mode | Rule |
|------|------|
| `REDUCING_BALANCE` | `EMI = round(F·r·(1+r)^n / ((1+r)^n − 1))` (`round(F/n)` at 0%). Each month `interest = round(balance·r)`, `principal = EMI − interest`; no month pays more than `balance + interest`, and the last month pays exactly `balance + interest` |
| `FLAT_RATE` | Total interest `I = round(F·r·n)` on the original amount. Each month repays `round(F/n)` of principal and `round(I/n)` of interest, never more than is left; the last month pays what is left of both |
| `NO_COST_EMI` (subvention) | The customer pays `F/n` a month; the merchant pays the lender's interest as an upfront discount. `P_loan = round((F/n)·(1 − (1+r)^−n)/r)` (`F` at 0%), `subvention_discount = F − P_loan`, then `REDUCING_BALANCE` on `P_loan` |

- **GST:** with `apply_gst_on_interest`, 18% of each instalment's interest,
  rounded per instalment; never on principal or the processing fee.
- **Due dates:** instalment `k` is due `k` calendar months after the purchase
  date, the day clamped to the month's end (`add_months_clamped`: 31 Jan →
  28 Feb, 31 Mar, 30 Apr …, no drift).
- **Totals:** `total_outlay = down_payment + Σ instalments + processing_fee +
  Σ gst`; `extra_cost_over_cash = total_outlay − purchase_amount`;
  `financed_principal` is the principal the schedule amortises (`P_loan` for
  `NO_COST_EMI`), so `financed_principal + subvention_discount = F`.
- **Exactness:** amounts are whole paise and `(1+r)^n` is the exact ratio
  `Aⁿ/Bⁿ` with `A = 1 200 000 + 1000·pct` and `B = 1 200 000`, inside a
  `decimal` context that traps every inexact or rounded step; each division
  rounds half-up from its exact quotient and remainder, so no result depends
  on a working precision.
- **Extreme terms:** the half-paisa rounding of the EMI compounds at the
  monthly rate, so at extreme terms the last instalment can differ noticeably
  from the EMI (₹500.00 at 100% over 120 months ends with a ₹541.67 balloon)
  or the loan is repaid early and the remaining instalments are 0.00 (₹1,000.00
  at 100% over 120 months is repaid in month 118). The principal still
  reconciles exactly.

Frozen reference vectors (₹60,000.00, ₹0 down, 6 months), reproduced exactly
by `test_emi_simulator.py` and through the API:

| Vector | Instalments | Interest | GST | Total outlay |
|--------|-------------|----------|-----|--------------|
| `REDUCING_BALANCE` 15%, fee ₹500 | 10,442.03 × 5, then 10,442.02 | 2,652.17 | — | 63,152.17 |
| `FLAT_RATE` 10% | 10,500.00 × 6 | 3,000.00 | — | 63,000.00 |
| `NO_COST_EMI` 15% (subvention 2,539.90; `P_loan` 57,460.10) | 10,000.00 × 5, then 10,000.01 | 2,539.91 | — | 60,000.01 |
| `NO_COST_EMI` 15% + GST | 10,000.00 × 5, then 10,000.01 | 2,539.91 | 457.19 | 60,457.20 |

### 2. Window and overlay

- `target_date` must lie in `d0 .. d0 + horizon_days`; otherwise **422
  `TARGET_DATE_OUT_OF_RANGE`** (checked before any ledger read).
- The baseline is the Milestone 7 projection with the same parameters (the
  safety buffer is always the profile's). A plan adds outflows to their days
  and replays the Milestone 7 daily recurrence (`cashflow.curve_point`:
  outflows before inflows, `opening(d) = closing(d − 1)`, same-day collisions
  re-evaluated), so `X` paid on day `d` lowers both L and U by `X` on `d` and
  every later day. Earmarks, inflows and the buffer are unchanged; the
  baseline is never modified.

### 3. Outcome and status (per plan, over the horizon)

```
breaches_buffer  = min(trough_unencumbered) < safety_buffer
causes_shortfall = min(trough_liquid) < 0.00
status           = SHORTFALL        if causes_shortfall
                   BREACHES_BUFFER  else if breaches_buffer
                   CLIFF_WARNING    else if the Milestone 7 horizon cliff of the simulated curve is triggered
                   SAFE             otherwise
post_purchase_sts = Milestone 7 Safe-to-Spend of the simulated curve
```

The flags describe the plan **with** the purchase; the baseline's own outcome
and Safe-to-Spend are reported beside it, so a breach that already existed is
visible as such.

### 4. The three plans

1. **Cash Now:** one outflow of `purchase_amount` on `target_date`.
2. **Delayed Purchase:** the earliest `d` in `target_date .. d0 +
   horizon_days` with `min(U(d0 .. d − 1)) >= buffer` and
   `min(U(d .. d0 + horizon_days)) − purchase_amount >= buffer`, i.e. paying
   on `d` keeps every horizon trough at or above the buffer (the lookahead is
   reported through the cliff, not used for the choice). A purchase only
   lowers the curve, so any baseline breach within the horizon means there is
   no such day: `earliest_safe_date`, `delay_days` and the impact are `null`
   ("Not safe within horizon"). `delay_days = d − target_date` (0 when the
   requested date is already safe).
3. **Hypothetical EMI (horizon separation):** the full amortisation (up to
   120 months) is reported **separately** from its bounded liquidity impact.
   The overlay adds `down_payment + processing_fee` on `target_date` (when
   above 0) and each instalment plus its GST on its due date when that date
   is within `d0 .. d0 + min(horizon_days + 7, 372)`. Each instalment is
   counted as `HORIZON` (due `<= d0 + horizon_days`), `LOOKAHEAD` (due in the
   7-day lookahead) or `BEYOND` (after the window; not overlaid, but part of
   the loan cost).

### 5. Saved scenarios

Only the inputs are stored (`app.purchase_scenarios`), never results.
Omitted horizon and certainty are resolved from the profile **when the
scenario is saved** and stored with it; re-evaluating uses the stored inputs,
today's `d0`, the current ledger and the profile's current safety buffer, so
a saved scenario whose date has passed is refused with 422
`TARGET_DATE_OUT_OF_RANGE`. It can still be read and archived, or loaded into
the form and saved again with a new date (scenarios have no edit route).
Archived scenarios can still be evaluated.

### Display (Milestone 8)

The Simulator tab shows the three plans side by side, the baseline U and the
chosen plan's U as step lines with the buffer line and the shaded lookahead,
and the full EMI loan (totals and amortisation table, with a "Beyond horizon"
badge on instalments outside the window) apart from the EMI's liquidity
impact. As in Milestone 7, numbers are converted only to place chart points;
every label shows the exact decimal string, and the client's only money
comparison (down payment below the price) is done on whole paise with
`BigInt`.

## Milestone 9: Financial Early Warning Alerts

Code: `backend/app/domain/alerts.py`, on top of the Milestone 7 projection and
Safe-to-Spend for the requested horizon and income certainty. Pure and
deterministic: no I/O, no clock, no AI, no floats. Alerts are **computed on
every read and never stored** (no alert table, no dismissals, no migration:
head stays `0007_purchase_scenarios`), and reading them never writes a ledger
row (proven by `test_m9_alerts_api.py::test_reading_alerts_writes_nothing`).
Every title, explanation and next step is a fixed template filled with exact
figures, and every figure in the text is also in the alert's typed
`evidence`.

### 1. Categories and severity

| Rank | Category | Severity | Raised when |
|------|----------|----------|-------------|
| 1 | `SHORTFALL` | CRITICAL | Lowest liquid trough (L) in `d0 .. d0 + H` is below 0.00 |
| 2 | `BUFFER_BREACH` | WARNING | Lowest L trough is at least 0.00 and lowest unencumbered trough (U) is below the safety buffer |
| 3 | `HORIZON_CLIFF` | WARNING | The Milestone 7 cliff is triggered (ADR-0003) |
| 4 | `ACCOUNT_SHORTFALL` | CRITICAL | Per active account: its projected minimum is below 0.00 (even when the aggregate stays positive) |
| 5 | `SAME_DAY_COLLISION` | WARNING | Per horizon day flagged `same_day_collision` (lookahead days never) |
| 6 | `STALE_SNAPSHOT` | WARNING / CRITICAL | Per active account: no anchor snapshot, or freshness `WARNING` (7–29 days) → WARNING; freshness `CRITICAL` (30 days or more) → CRITICAL. `FRESH` raises nothing |
| 7 | `OVERDUE_BILL` | WARNING / CRITICAL | `PENDING` expense occurrence on an active account, 1–30 days past its date → WARNING; more than 30 → CRITICAL |
| 8 | `OVERDUE_INCOME` | INFO | `PENDING` income occurrence on an active account past its date (never projected) |
| 9 | `POTENTIAL_DOUBLE_COUNT` | WARNING | (a) an untimed transaction on the same day as an `AS_OF_TIMESTAMP` anchor, left out of the replay (ADR-0001); (b) a `PENDING` occurrence whose best unlinked transaction scores 70 or more |
| 10 | `BUDGET_PACE` | CRITICAL / WARNING | See §3 |

`SHORTFALL` and `BUFFER_BREACH` never both appear: a cash shortfall already
breaches the buffer, so the `SHORTFALL` evidence carries the unencumbered
minimum and the buffer instead of a second alert.

`amount_inr` is never negative: it is the size of the problem (the shortfall
below 0.00 or below the buffer, an account's shortfall, the expected amount of
an overdue or duplicate occurrence, the ambiguous transaction's amount, a
budget's spend), or `null` for `STALE_SNAPSHOT`.

### 2. Potential double counts (b)

Candidates are scored with the Milestone 5 scorer
(`app.domain.reconciliation.rank_candidates`, ADR-0009): non-voided,
non-transfer transactions of the occurrence's type on the **same account**,
dated within **31 days** of the expected date (the window of the Milestone 5
match candidates) and **not already linked** to a `SETTLED_WITH_TXN`
occurrence. Only the best candidate is reported, and only at a score of 70 or
more.

### 3. Budget pace

Budgets are those for the calendar month of `d0`. Spend follows the Milestone
5 rule (non-voided `EXPENSE` minus non-voided `REFUND` in the category) but
counts only transactions dated **on or before `d0`**, so a future-dated
expense shows on the Budgets screen before it moves the pace.

- `spent_pct = spent × 100 / limit` and
  `projected_month_end = spent × days_in_month / day_of_month`, each rounded
  half-up to two decimals.
- **CRITICAL** when `spent >= limit`.
- **WARNING** when `spent_pct >= 80.00`, or from day 5 of the month when
  `spent_pct >= 50.00` and spending is ahead of pace
  (`spent × days_in_month > limit × day_of_month`, compared exactly).
- The 80.00 and 50.00 thresholds compare the rounded percentage.

### 4. Order and keys

Alerts are sorted by `(severity rank, category rank, relevant_date or
date.max, -(amount_inr or 0), alert_key)`, so the order never depends on input
order. `alert_key` is `"{category}:{scope}"`: `aggregate` for `SHORTFALL`,
`BUFFER_BREACH` and `HORIZON_CLIFF`; the account, occurrence or budget id; the
ISO date for a collision; `transaction:<id>` or `occurrence:<id>` for the two
double-count cases. The summary counts every alert by severity and by category
(all ten, in rank order) before any filter.

### Display (Milestone 9)

The Alerts tab shows the server's text and evidence as sent; the client does
no financial arithmetic. Evidence values are formatted by kind (INR through
`formatINR`, a percentage with `%`, dates and months as words, Yes/No);
internal ids are kept under "Reference ids". Severity is shown with an icon
and a word as well as a colour.
