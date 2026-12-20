"""Safe-to-Spend (STS) and the evidence-based Horizon Cliff (Milestone 7; ADR-0003).

Pure: reads a :class:`~app.domain.cashflow.Projection`, no I/O, no clock, no
floats. ``buffer`` is the projection's ``safety_buffer_inr``.

Safe-to-Spend, over the horizon ``d0 .. d0 + horizon_days``:

* ``min_unencumbered`` = the lowest ``trough_unencumbered_inr``;
  ``binding_trough_date`` = the earliest day that reaches it.
* ``safe_to_spend = max(0.00, min_unencumbered - buffer)``: the most that can
  be spent today without the unencumbered trough (cash minus earmarks, outflows
  before inflows) ever dropping below the buffer within the horizon.
* ``binding_drivers``: the largest projected outflows (scheduled expenses,
  future-dated debits, late manual settlements) and earmarks dated on or
  before ``binding_trough_date``; at most :data:`MAX_BINDING_DRIVERS`, ordered
  by amount (descending), then date, kind and id.

Horizon Cliff, over the 7-day lookahead ``d0 + horizon_days + 1 ..
d0 + min(horizon_days + 7, 372)`` (so a 365-day horizon looks to day 372):

* ``lookahead_min_u`` = the lowest ``trough_unencumbered_inr`` in the window,
  reached first on ``lookahead_min_date``.
* ``projected_u_after_sts = lookahead_min_u - safe_to_spend``: the window's
  trough if the user spends the whole STS today.
* **Rule:** ``triggered = lookahead_min_u < min_unencumbered AND
  projected_u_after_sts < buffer``: spending today's STS would breach the
  buffer *because of something just past the horizon* (evidence in the
  window, not a guess). Spending ``safe_to_spend`` lowers every later day by
  the same amount, so when the horizon itself is healthy (``min_unencumbered
  >= buffer``) this is exactly ``lookahead_min_u < min_unencumbered``. When the
  horizon already breaches the buffer (STS is 0), a window that is also below
  the buffer but *not deeper* than the horizon trough does not trigger: the
  breach is already reported by STS = 0 and nothing new lies past the horizon.
  Only a deeper trough in the window does.
* ``cliff_date`` = ``lookahead_min_date`` when triggered, otherwise ``None``.
* ``cliff_safe_sts = max(0.00, min(min_unencumbered, lookahead_min_u) - buffer)``:
  what is safe to spend if the horizon were stretched over the window. When the
  cliff is not triggered it equals ``safe_to_spend``.

Warnings summary (:func:`summarize_warnings`): counts only, no alerts inbox
(Milestone 8+). Snapshot counts are per active account (``WARNING`` is
``stale_warning``, ``CRITICAL`` is ``stale_critical``); collisions are counted
over the horizon days only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from app.domain.cashflow import ZERO, CurvePoint, FlowItem, Projection

MAX_BINDING_DRIVERS: Final = 5


@dataclass(frozen=True, slots=True)
class HorizonCliff:
    triggered: bool
    lookahead_days: int
    lookahead_start_date: date
    lookahead_end_date: date
    lookahead_min_unencumbered_inr: Decimal
    lookahead_min_date: date
    cliff_date: date | None
    projected_unencumbered_after_sts_inr: Decimal
    cliff_safe_sts_inr: Decimal


@dataclass(frozen=True, slots=True)
class WarningsSummary:
    missing_snapshot_count: int
    stale_warning_count: int
    stale_critical_count: int
    overdue_expense_count: int
    severely_overdue_expense_count: int
    overdue_income_count: int
    same_day_collision_count: int
    ambiguous_same_day_txn_count: int
    account_shortfall_count: int


@dataclass(frozen=True, slots=True)
class SafeToSpend:
    safe_to_spend_inr: Decimal
    safety_buffer_inr: Decimal
    min_liquid_balance_inr: Decimal
    min_liquid_date: date
    min_unencumbered_balance_inr: Decimal
    binding_trough_date: date
    binding_drivers: tuple[FlowItem, ...]
    horizon_cliff: HorizonCliff


def _lowest(points: tuple[CurvePoint, ...], *, unencumbered: bool) -> tuple[Decimal, date]:
    """The lowest trough and the earliest date that reaches it."""
    if not points:
        raise ValueError("a curve needs at least one point")
    return min(
        (p.trough_unencumbered_inr if unencumbered else p.trough_liquid_inr, p.date) for p in points
    )


def binding_drivers(projection: Projection, binding_date: date) -> tuple[FlowItem, ...]:
    candidates = [
        item
        for item in (*projection.outflow_items, *projection.earmark_items)
        if item.date <= binding_date
    ]
    candidates.sort(key=lambda i: (-i.amount_inr, i.date, i.kind, str(i.source_id)))
    return tuple(candidates[:MAX_BINDING_DRIVERS])


def horizon_cliff(
    projection: Projection, *, min_unencumbered: Decimal, safe_to_spend: Decimal
) -> HorizonCliff:
    buffer = projection.params.safety_buffer_inr
    window = projection.lookahead_points
    lookahead_min, lookahead_date = _lowest(window, unencumbered=True)
    projected = lookahead_min - safe_to_spend
    triggered = lookahead_min < min_unencumbered and projected < buffer
    return HorizonCliff(
        triggered=triggered,
        lookahead_days=len(window),
        lookahead_start_date=window[0].date,
        lookahead_end_date=window[-1].date,
        lookahead_min_unencumbered_inr=lookahead_min,
        lookahead_min_date=lookahead_date,
        cliff_date=lookahead_date if triggered else None,
        projected_unencumbered_after_sts_inr=projected,
        cliff_safe_sts_inr=max(ZERO, min(min_unencumbered, lookahead_min) - buffer),
    )


def compute_sts(projection: Projection) -> SafeToSpend:
    buffer = projection.params.safety_buffer_inr
    horizon = projection.horizon_points
    min_liquid, min_liquid_date = _lowest(horizon, unencumbered=False)
    min_unencumbered, binding_date = _lowest(horizon, unencumbered=True)
    safe_to_spend = max(ZERO, min_unencumbered - buffer)
    return SafeToSpend(
        safe_to_spend_inr=safe_to_spend,
        safety_buffer_inr=buffer,
        min_liquid_balance_inr=min_liquid,
        min_liquid_date=min_liquid_date,
        min_unencumbered_balance_inr=min_unencumbered,
        binding_trough_date=binding_date,
        binding_drivers=binding_drivers(projection, binding_date),
        horizon_cliff=horizon_cliff(
            projection, min_unencumbered=min_unencumbered, safe_to_spend=safe_to_spend
        ),
    )


def summarize_warnings(projection: Projection) -> WarningsSummary:
    accounts = projection.accounts
    return WarningsSummary(
        missing_snapshot_count=sum(1 for a in accounts if a.missing_snapshot),
        stale_warning_count=sum(1 for a in accounts if a.freshness_status == "WARNING"),
        stale_critical_count=sum(1 for a in accounts if a.freshness_status == "CRITICAL"),
        overdue_expense_count=projection.overdue.overdue_expense_count,
        severely_overdue_expense_count=projection.overdue.severely_overdue_expense_count,
        overdue_income_count=projection.overdue.overdue_income_count,
        same_day_collision_count=projection.same_day_collision_count,
        ambiguous_same_day_txn_count=sum(len(a.ambiguous_same_day_txn_ids) for a in accounts),
        account_shortfall_count=sum(1 for a in accounts if a.has_account_shortfall),
    )
