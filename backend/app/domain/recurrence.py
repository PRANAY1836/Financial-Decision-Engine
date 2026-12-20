"""Deterministic recurrence dates for recurring rules (ADR-0005). Pure: no I/O, no clock.

Every date is computed from the rule's ``anchor_date``, never from the
previous occurrence, so month-end clamping never drifts:

* ``WEEKLY`` / ``BIWEEKLY``: ``anchor + n * 7`` / ``anchor + n * 14`` days.
* ``MONTHLY`` / ``QUARTERLY`` / ``YEARLY``: ``anchor + n * 1`` / ``3`` / ``12``
  months, with the day clamped to the last day of the target month:
  ``2026-01-31 -> 2026-02-28 -> 2026-03-31 -> 2026-04-30``;
  ``2024-02-29 -> 2025-02-28 -> 2026-02-28 -> 2027-02-28 -> 2028-02-29``.

``occurrence_dates`` returns the dates in ``[window_start, window_end]`` that
are on or after ``anchor_date`` and on or before ``end_date`` (if any), in
ascending order.

The materialization window is ``[max(anchor_date, d0 - 31 days), d0 + 372
days]`` where ``d0`` is the caller's local date: 372 days feeds Milestone 7's
cliff lookahead, and the 31-day lookback lets a rule created a few days after
its due date still produce that (overdue) occurrence to settle.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Final

CADENCE_DAYS: Final = {"WEEKLY": 7, "BIWEEKLY": 14}
CADENCE_MONTHS: Final = {"MONTHLY": 1, "QUARTERLY": 3, "YEARLY": 12}
CADENCES: Final = tuple(CADENCE_DAYS) + tuple(CADENCE_MONTHS)

MATERIALIZATION_HORIZON_DAYS: Final = 372
MATERIALIZATION_LOOKBACK_DAYS: Final = 31


def add_months_clamped(anchor: date, months: int) -> date:
    """``anchor`` plus ``months`` calendar months, day clamped to the month's end."""
    month_index = anchor.year * 12 + (anchor.month - 1) + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def nth_occurrence(cadence: str, anchor: date, n: int) -> date:
    """The ``n``-th date (``n = 0`` is the anchor itself) of a cadence."""
    if n < 0:
        raise ValueError("n must be >= 0")
    if cadence in CADENCE_DAYS:
        return anchor + timedelta(days=CADENCE_DAYS[cadence] * n)
    if cadence in CADENCE_MONTHS:
        return add_months_clamped(anchor, CADENCE_MONTHS[cadence] * n)
    raise ValueError(f"unknown cadence: {cadence}")


def _first_index_on_or_after(cadence: str, anchor: date, start: date) -> int:
    """Smallest ``n`` whose date is >= ``start`` (``start`` > ``anchor``)."""
    if cadence in CADENCE_DAYS:
        step = CADENCE_DAYS[cadence]
        return -(-(start - anchor).days // step)  # ceiling division
    step = CADENCE_MONTHS[cadence]
    months_between = (start.year - anchor.year) * 12 + (start.month - anchor.month)
    # Clamping can only move a date earlier within its month, so starting one
    # step before the month distance and walking forward is exact.
    n = max(0, months_between // step - 1)
    while nth_occurrence(cadence, anchor, n) < start:
        n += 1
    return n


def occurrence_dates(
    cadence: str,
    anchor_date: date,
    *,
    window_start: date,
    window_end: date,
    end_date: date | None = None,
) -> list[date]:
    """All rule dates in ``[window_start, window_end]``, capped by ``end_date``."""
    if cadence not in CADENCES:
        raise ValueError(f"unknown cadence: {cadence}")
    if end_date is not None and end_date < anchor_date:
        raise ValueError("end_date must be on or after anchor_date")
    last = window_end if end_date is None else min(window_end, end_date)
    first = max(window_start, anchor_date)
    if first > last:
        return []
    n = 0 if first == anchor_date else _first_index_on_or_after(cadence, anchor_date, first)
    dates: list[date] = []
    while True:
        current = nth_occurrence(cadence, anchor_date, n)
        if current > last:
            return dates
        dates.append(current)
        n += 1


def materialization_window(anchor_date: date, today: date) -> tuple[date, date]:
    """``[max(anchor, today - 31d), today + 372d]`` (see the module docstring)."""
    start = max(anchor_date, today - timedelta(days=MATERIALIZATION_LOOKBACK_DAYS))
    return start, today + timedelta(days=MATERIALIZATION_HORIZON_DAYS)
