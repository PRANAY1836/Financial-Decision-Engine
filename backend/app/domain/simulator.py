"""Pure Purchase Impact Simulator: Cash Now, Delayed Purchase, Hypothetical EMI (Milestone 8).

ADR-0003 (Safe-to-Spend and the horizon cliff) and ADR-0010 (EMI horizon
separation, NO_COST_EMI). Read-only what-if analysis on top of the Milestone 7
engine: no I/O, no clock, no floats, no AI. The caller projects the baseline
with :func:`app.domain.cashflow.project`; :func:`simulate` overlays each way of
paying on a copy of the baseline's daily curve and re-runs
:func:`app.domain.sts.compute_sts`. The baseline is never changed (every value
is immutable) and nothing is stored.

Window: ``d0 <= target_date <= d0 + horizon_days``, else
:class:`TargetDateOutOfRangeError` (a ``ValueError``).

Overlay: extra outflows are added to the outflows of their day and the
Milestone 7 recurrence is replayed (outflows before inflows, ``opening(d) =
closing(d - 1)``, :func:`app.domain.cashflow.curve_point`), so ``X`` paid on
day ``d`` lowers both ``L`` and ``U`` by ``X`` on ``d`` and on every later day.
Earmarks, inflows and the safety buffer are unchanged; same-day collisions are
re-evaluated on the new curve.

Outcome of a plan (the baseline, or the baseline plus one way of paying), over
the horizon ``d0 .. d0 + horizon_days``:

* ``breaches_buffer``: the lowest unencumbered trough is below the buffer;
* ``causes_shortfall``: the lowest liquid trough is below 0.00;
* ``status``: ``SHORTFALL`` if ``causes_shortfall``, else ``BREACHES_BUFFER``
  if ``breaches_buffer``, else ``CLIFF_WARNING`` if the Milestone 7 horizon
  cliff of the simulated curve is triggered, else ``SAFE``.

The flags describe the plan with the purchase; the baseline outcome is
reported beside it, so a breach that was already there is visible as such.

1. Cash Now: one outflow of ``purchase_amount`` on ``target_date``.
2. Delayed Purchase: the earliest ``d`` in ``target_date .. d0 +
   horizon_days`` such that paying ``purchase_amount`` on ``d`` keeps every
   unencumbered trough of ``d0 .. d0 + horizon_days`` at or above the buffer,
   i.e. ``min(U(d0 .. d - 1)) >= buffer`` and ``min(U(d .. d0 + horizon_days))
   - purchase_amount >= buffer``. A purchase only lowers the curve, so any
   baseline breach within the horizon means there is no such day (``None``).
   ``delay_days = d - target_date``; the outcome is the plan paid on ``d``.
3. Hypothetical EMI (ADR-0010 horizon separation): the full amortisation
   (:func:`app.domain.emi.build_schedule`, up to 120 months) is reported
   separately from its bounded liquidity impact. The overlay adds
   ``down_payment + processing_fee`` on ``target_date`` (when above 0) and each
   instalment plus its GST on its due date when that date is within ``d0 ..
   d0 + lookahead_end_day`` (at most day 372). Instalments are counted as in
   the horizon (``<= d0 + horizon_days``), in the 7-day lookahead (``<= d0 +
   lookahead_end_day``) or beyond the window (not overlaid).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from app.domain.cashflow import ZERO, CurvePoint, Projection, curve_point
from app.domain.emi import EmiSchedule, EmiTerms, build_schedule
from app.domain.sts import SafeToSpend, compute_sts

SimulationStatus = Literal["SAFE", "CLIFF_WARNING", "BREACHES_BUFFER", "SHORTFALL"]
InstallmentWindow = Literal["HORIZON", "LOOKAHEAD", "BEYOND"]


class TargetDateOutOfRangeError(ValueError):
    """``target_date`` is before ``d0`` or after ``d0 + horizon_days``."""


@dataclass(frozen=True, slots=True)
class Purchase:
    amount_inr: Decimal  # > 0
    target_date: date
    emi: EmiTerms | None = None  # None: no hypothetical EMI

    def __post_init__(self) -> None:
        if not self.amount_inr.is_finite() or self.amount_inr <= 0:
            raise ValueError("amount_inr must be greater than 0")


@dataclass(frozen=True, slots=True)
class PlanOutcome:
    projection: Projection  # the curve with the plan applied (d0 .. d0 + lookahead_end_day)
    sts: SafeToSpend  # recomputed on that curve
    breaches_buffer: bool
    causes_shortfall: bool
    status: SimulationStatus


@dataclass(frozen=True, slots=True)
class DelayedPurchase:
    earliest_safe_date: date | None
    delay_days: int | None
    outcome: PlanOutcome | None  # the plan paid on earliest_safe_date


@dataclass(frozen=True, slots=True)
class EmiPlan:
    schedule: EmiSchedule  # the full amortisation, independent of the horizon
    upfront_outflow_inr: Decimal  # down payment + processing fee on target_date
    installment_windows: tuple[InstallmentWindow, ...]  # one per instalment, in order
    outcome: PlanOutcome  # the bounded liquidity overlay

    @property
    def installments_in_horizon_count(self) -> int:
        return self.installment_windows.count("HORIZON")

    @property
    def installments_in_lookahead_count(self) -> int:
        return self.installment_windows.count("LOOKAHEAD")

    @property
    def installments_beyond_window_count(self) -> int:
        return self.installment_windows.count("BEYOND")


@dataclass(frozen=True, slots=True)
class Simulation:
    purchase: Purchase
    baseline: PlanOutcome
    cash_now: PlanOutcome
    delayed: DelayedPurchase
    emi: EmiPlan | None


def assess(projection: Projection) -> PlanOutcome:
    """Safe-to-Spend, the two flags and the status of one (possibly simulated) curve."""
    sts = compute_sts(projection)
    breaches_buffer = sts.min_unencumbered_balance_inr < sts.safety_buffer_inr
    causes_shortfall = sts.min_liquid_balance_inr < 0
    status: SimulationStatus
    if causes_shortfall:
        status = "SHORTFALL"
    elif breaches_buffer:
        status = "BREACHES_BUFFER"
    elif sts.horizon_cliff.triggered:
        status = "CLIFF_WARNING"
    else:
        status = "SAFE"
    return PlanOutcome(projection, sts, breaches_buffer, causes_shortfall, status)


def overlay_outflows(baseline: Projection, extra: Mapping[date, Decimal]) -> Projection:
    """A copy of ``baseline`` with ``extra`` outflows added; ``baseline`` is left as it is."""
    first, last = baseline.points[0].date, baseline.points[-1].date
    for day, amount in extra.items():
        if not first <= day <= last:
            raise ValueError(f"an extra outflow on {day} is outside {first} .. {last}")
        if not amount.is_finite() or amount < 0:
            raise ValueError("an extra outflow must be a non-negative amount")
    buffer = baseline.params.safety_buffer_inr
    opening = baseline.points[0].opening_liquid_inr
    points: list[CurvePoint] = []
    for base in baseline.points:
        flows = (base.outflows_inr + extra.get(base.date, ZERO), base.inflows_inr)
        point = curve_point(base.date, opening, flows, base.earmarked_cumulative_inr, buffer)
        points.append(point)
        opening = point.closing_liquid_inr
    return replace(baseline, points=tuple(points))


def check_target_date(d0: date, horizon_days: int, target_date: date) -> None:
    """Raise :class:`TargetDateOutOfRangeError` unless ``d0 <= target_date <= d0 + horizon``."""
    horizon_end = d0 + timedelta(days=horizon_days)
    if not d0 <= target_date <= horizon_end:
        raise TargetDateOutOfRangeError(
            f"target_date must be within {d0} .. {horizon_end} (d0 .. d0 + horizon)"
        )


def _check_window(baseline: Projection, target_date: date) -> None:
    check_target_date(baseline.d0, baseline.params.horizon_days, target_date)


def _earliest_safe_offset(baseline: Projection, amount: Decimal, start: int) -> int | None:
    """First horizon offset ``>= start`` where paying ``amount`` keeps every U trough >= buffer."""
    buffer = baseline.params.safety_buffer_inr
    troughs = [point.trough_unencumbered_inr for point in baseline.horizon_points]
    if any(trough < buffer for trough in troughs[:start]):
        return None  # already breached before the earliest candidate day
    suffix_min = troughs[:]
    for offset in range(len(troughs) - 2, -1, -1):
        suffix_min[offset] = min(troughs[offset], suffix_min[offset + 1])
    for offset in range(start, len(troughs)):
        if suffix_min[offset] - amount >= buffer:
            return offset
        if troughs[offset] < buffer:
            return None  # every later day keeps this breach before the purchase
    return None


def delayed_purchase(baseline: Projection, purchase: Purchase) -> DelayedPurchase:
    _check_window(baseline, purchase.target_date)
    start = (purchase.target_date - baseline.d0).days
    offset = _earliest_safe_offset(baseline, purchase.amount_inr, start)
    if offset is None:
        return DelayedPurchase(earliest_safe_date=None, delay_days=None, outcome=None)
    day = baseline.d0 + timedelta(days=offset)
    return DelayedPurchase(
        earliest_safe_date=day,
        delay_days=offset - start,
        outcome=assess(overlay_outflows(baseline, {day: purchase.amount_inr})),
    )


def emi_plan(baseline: Projection, purchase: Purchase, terms: EmiTerms) -> EmiPlan:
    _check_window(baseline, purchase.target_date)
    schedule = build_schedule(purchase.amount_inr, terms, purchase.target_date)
    horizon_end = baseline.d0 + timedelta(days=baseline.params.horizon_days)
    window_end = baseline.d0 + timedelta(days=baseline.lookahead_end_day)
    upfront = terms.down_payment_inr + terms.processing_fee_inr
    extra: dict[date, Decimal] = {}
    if upfront > 0:
        extra[purchase.target_date] = upfront
    windows: list[InstallmentWindow] = []
    for installment in schedule.installments:
        due = installment.due_date
        if due > window_end:
            windows.append("BEYOND")
            continue
        windows.append("HORIZON" if due <= horizon_end else "LOOKAHEAD")
        extra[due] = extra.get(due, ZERO) + installment.total_payment_inr
    return EmiPlan(
        schedule=schedule,
        upfront_outflow_inr=upfront,
        installment_windows=tuple(windows),
        outcome=assess(overlay_outflows(baseline, extra)),
    )


def simulate(baseline: Projection, purchase: Purchase) -> Simulation:
    """Cash Now, Delayed Purchase and (with EMI terms) Hypothetical EMI against ``baseline``."""
    _check_window(baseline, purchase.target_date)
    return Simulation(
        purchase=purchase,
        baseline=assess(baseline),
        cash_now=assess(overlay_outflows(baseline, {purchase.target_date: purchase.amount_inr})),
        delayed=delayed_purchase(baseline, purchase),
        emi=None if purchase.emi is None else emi_plan(baseline, purchase, purchase.emi),
    )
