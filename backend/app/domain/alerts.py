"""Financial Early Warning Alerts (Milestone 9): explainable, deterministic, computed on read.

Pure: no I/O, no clock, no floats, no AI. ``Decimal``, ``date`` and ``UUID``
only. Every title, explanation and action hint is a fixed template filled in
with exact figures that also appear in the alert's ``evidence``. Nothing is
stored: the service evaluates the caller's live data on every read.

Inputs: the Milestone 7 :class:`~app.domain.cashflow.Projection` and
:class:`~app.domain.sts.SafeToSpend` for the requested horizon and income
certainty, the :class:`~app.domain.cashflow.CashflowInputs` they were built
from, and :class:`AlertInputs`: the budgets for the month of ``d0`` (with
category names), ledger rows for budget spend and the duplicate check, the ids
of transactions already linked to a ``SETTLED_WITH_TXN`` occurrence, and the
categories of the pending occurrences.

Categories, in rank order (``amount_inr`` is never negative: it is the size
of the problem, so a larger amount sorts first):

======================  ========  ==================================================
SHORTFALL               CRITICAL  lowest liquid trough < 0.00 in ``d0 .. d0 + H``
BUFFER_BREACH           WARNING   lowest liquid trough >= 0.00 and lowest
                                  unencumbered trough < safety buffer
HORIZON_CLIFF           WARNING   ``sts.horizon_cliff.triggered`` (ADR-0003)
ACCOUNT_SHORTFALL       CRITICAL  per active account: projected minimum < 0.00
SAME_DAY_COLLISION      WARNING   per horizon day flagged ``same_day_collision``
STALE_SNAPSHOT          WARNING   per active account: no anchor, or freshness WARNING
                        CRITICAL  freshness CRITICAL (ADR-0005: 30 days or older)
OVERDUE_BILL            WARNING   ``PENDING`` EXPENSE 1-30 days past its date
                        CRITICAL  more than 30 days past its date
OVERDUE_INCOME          INFO      ``PENDING`` INCOME past its date (never projected)
POTENTIAL_DOUBLE_COUNT  WARNING   (a) a same-day untimed transaction left out under an
                                  ``AS_OF_TIMESTAMP`` anchor (ADR-0001);
                                  (b) a ``PENDING`` occurrence whose best unlinked
                                  transaction scores >= 70 (ADR-0009 scorer)
BUDGET_PACE             CRITICAL  spent >= limit
                        WARNING   spent_pct >= 80.00, or from day 5: spent_pct >= 50.00
                                  and spent * days_in_month > limit * day_of_month
======================  ========  ==================================================

* SHORTFALL and BUFFER_BREACH are mutually exclusive: a cash shortfall already
  breaches the buffer, so SHORTFALL's evidence carries the unencumbered
  minimum and the buffer instead of a second alert.
* (b) scores, with :func:`app.domain.reconciliation.rank_candidates`, the
  non-voided, non-transfer transactions of the occurrence's type on the same
  account, dated within :data:`MATCH_WINDOW_DAYS` of the expected date (the
  window of the Milestone 5 match candidates) and not linked to any occurrence.
* BUDGET_PACE uses the Milestone 5 budget-spend rule (non-voided ``EXPENSE``
  minus non-voided ``REFUND`` transactions in the category, ``POSTED`` or
  ``PENDING``; transfers are never either type) for the calendar month of
  ``d0``, counting only transactions dated on or before ``d0``.
  ``spent_pct = spent * 100 / limit`` and ``projected_month_end = spent *
  days_in_month / day_of_month``, both rounded half-up to two decimals; the
  80.00 and 50.00 thresholds compare the rounded percentage.

Order: ``(severity rank, category rank, relevant_date or date.max,
-(amount_inr or 0), alert_key)``. ``alert_key`` is ``"{category}:{scope}"``:
``aggregate`` for the three whole-horizon alerts, the account, occurrence or
budget id, the ISO date for a collision, and ``transaction:<id>`` or
``occurrence:<id>`` for the two double-count cases.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal, get_args
from uuid import UUID

from app.domain.cashflow import (
    SEVERELY_OVERDUE_AFTER_DAYS,
    ZERO,
    AccountProjection,
    CashflowInputs,
    OccurrenceInput,
    Projection,
)
from app.domain.reconciliation import OccurrenceFacts, TransactionFacts, rank_candidates
from app.domain.sts import SafeToSpend

AlertSeverity = Literal["CRITICAL", "WARNING", "INFO"]
AlertCategory = Literal[
    "SHORTFALL",
    "BUFFER_BREACH",
    "HORIZON_CLIFF",
    "ACCOUNT_SHORTFALL",
    "SAME_DAY_COLLISION",
    "STALE_SNAPSHOT",
    "OVERDUE_BILL",
    "OVERDUE_INCOME",
    "POTENTIAL_DOUBLE_COUNT",
    "BUDGET_PACE",
]
EvidenceKind = Literal["INR", "PERCENT", "DATE", "MONTH", "INT", "BOOL", "TEXT", "ID"]
EvidenceValue = Decimal | date | int | bool | str | UUID | None

ALERT_SEVERITIES: Final[tuple[AlertSeverity, ...]] = get_args(AlertSeverity)
ALERT_CATEGORIES: Final[tuple[AlertCategory, ...]] = get_args(AlertCategory)
SEVERITY_RANK: Final[Mapping[str, int]] = {s: i for i, s in enumerate(ALERT_SEVERITIES)}
CATEGORY_RANK: Final[Mapping[str, int]] = {c: i for i, c in enumerate(ALERT_CATEGORIES)}

OVERDUE_CRITICAL_AFTER_DAYS: Final = SEVERELY_OVERDUE_AFTER_DAYS
DOUBLE_COUNT_MIN_SCORE: Final = 70
MATCH_WINDOW_DAYS: Final = 31
MAX_DRIVER_EVIDENCE: Final = 3
BUDGET_WARNING_PCT: Final = Decimal("80.00")
BUDGET_PACE_MIN_PCT: Final = Decimal("50.00")
BUDGET_PACE_FROM_DAY: Final = 5
HUNDREDTH: Final = Decimal("0.01")

AMBIGUOUS_SAME_DAY_TXN: Final = "AMBIGUOUS_SAME_DAY_TXN"
LIKELY_DUPLICATE_OCCURRENCE: Final = "LIKELY_DUPLICATE_OCCURRENCE"

_MONTH_NAMES: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


# --- Inputs and outputs -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BudgetInput:
    budget_id: UUID
    category_id: UUID
    category_name: str
    month_start: date
    limit_inr: Decimal


@dataclass(frozen=True, slots=True)
class LedgerTransaction:
    """A ledger row with the fields budget spend and the duplicate check need."""

    id: UUID
    account_id: UUID
    category_id: UUID | None
    txn_type: str
    status: str
    transfer_id: UUID | None
    txn_date: date
    amount_inr: Decimal
    title: str


@dataclass(frozen=True, slots=True)
class AlertInputs:
    budgets: Sequence[BudgetInput] = ()
    ledger_transactions: Sequence[LedgerTransaction] = ()
    matched_transaction_ids: frozenset[UUID] = frozenset()
    occurrence_category_ids: Mapping[UUID, UUID | None] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Evidence:
    key: str
    kind: EvidenceKind
    value: EvidenceValue


@dataclass(frozen=True, slots=True)
class Alert:
    alert_key: str
    category: AlertCategory
    severity: AlertSeverity
    title: str
    explanation: str
    action_hint: str
    relevant_date: date | None
    amount_inr: Decimal | None
    evidence: tuple[Evidence, ...]

    def evidence_value(self, key: str) -> EvidenceValue:
        """The value of one evidence item (``KeyError`` if the alert has no such key)."""
        for item in self.evidence:
            if item.key == key:
                return item.value
        raise KeyError(key)


@dataclass(frozen=True, slots=True)
class AlertsSummary:
    total_count: int
    critical_count: int
    warning_count: int
    info_count: int
    by_category: Mapping[AlertCategory, int]  # every category, in rank order


@dataclass(frozen=True, slots=True)
class AlertsReport:
    summary: AlertsSummary
    alerts: tuple[Alert, ...]

    def filtered(
        self, *, severity: AlertSeverity | None = None, category: AlertCategory | None = None
    ) -> tuple[Alert, ...]:
        """The alerts matching both filters (``None`` matches everything), in report order."""
        return tuple(
            alert
            for alert in self.alerts
            if (severity is None or alert.severity == severity)
            and (category is None or alert.category == category)
        )


# --- Text and evidence helpers --------------------------------------------------------------


def format_rupees(amount: Decimal) -> str:
    """``Decimal("-125000.5")`` -> ``"-₹1,25,000.50"`` (en-IN grouping, as the frontend shows)."""
    quantized = amount.quantize(HUNDREDTH, rounding=ROUND_HALF_UP)
    sign = "-" if quantized < 0 else ""
    whole, fraction = f"{abs(quantized):.2f}".split(".")
    head, groups = whole[:-3], [whole[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join(groups)}.{fraction}"


def format_day(value: date) -> str:
    """``2026-03-20`` -> ``"20 Mar 2026"`` (as the frontend shows a date)."""
    return f"{value.day} {_MONTH_NAMES[value.month - 1][:3]} {value.year}"


def format_month(value: date) -> str:
    """``2026-03-01`` -> ``"March 2026"``."""
    return f"{_MONTH_NAMES[value.month - 1]} {value.year}"


def _days(count: int) -> str:
    return f"{count} day" if count == 1 else f"{count} days"


def _inr(key: str, value: Decimal) -> Evidence:
    return Evidence(key, "INR", value)


def _day(key: str, value: date | None) -> Evidence:
    return Evidence(key, "DATE", value)


def _int(key: str, value: int | None) -> Evidence:
    return Evidence(key, "INT", value)


def _text(key: str, value: str) -> Evidence:
    return Evidence(key, "TEXT", value)


def _ref(key: str, value: UUID | None) -> Evidence:
    return Evidence(key, "ID", value)


def _flag(key: str, *, value: bool) -> Evidence:
    return Evidence(key, "BOOL", value)


def _sort_key(alert: Alert) -> tuple[int, int, date, Decimal, str]:
    return (
        SEVERITY_RANK[alert.severity],
        CATEGORY_RANK[alert.category],
        alert.relevant_date or date.max,
        -(alert.amount_inr or ZERO),
        alert.alert_key,
    )


# --- Whole-horizon alerts ---------------------------------------------------------------------


def _driver_evidence(sts: SafeToSpend) -> list[Evidence]:
    evidence: list[Evidence] = []
    for rank, driver in enumerate(sts.binding_drivers[:MAX_DRIVER_EVIDENCE], start=1):
        evidence.append(_text(f"binding_driver_{rank}_title", driver.title))
        evidence.append(_inr(f"binding_driver_{rank}_amount_inr", driver.amount_inr))
    return evidence


def shortfall_alerts(projection: Projection, sts: SafeToSpend) -> list[Alert]:
    lowest = sts.min_liquid_balance_inr
    if lowest >= 0:
        return []
    horizon, buffer = projection.params.horizon_days, sts.safety_buffer_inr
    return [
        Alert(
            alert_key="SHORTFALL:aggregate",
            category="SHORTFALL",
            severity="CRITICAL",
            title="Cash shortfall projected",
            explanation=(
                f"Liquid cash across your active accounts is projected to fall to "
                f"{format_rupees(lowest)} on {format_day(sts.min_liquid_date)}, within the next "
                f"{_days(horizon)}. Unencumbered cash bottoms out at "
                f"{format_rupees(sts.min_unencumbered_balance_inr)} against your "
                f"{format_rupees(buffer)} safety buffer."
            ),
            action_hint=(
                "Open the Overview tab to see the outflows that hold the balance down, and check "
                "that each one is still due and that every account balance is current."
            ),
            relevant_date=sts.min_liquid_date,
            amount_inr=-lowest,
            evidence=(
                _inr("min_liquid_balance_inr", lowest),
                _day("min_liquid_date", sts.min_liquid_date),
                _inr("shortfall_inr", -lowest),
                _inr("min_unencumbered_balance_inr", sts.min_unencumbered_balance_inr),
                _day("binding_trough_date", sts.binding_trough_date),
                _inr("safety_buffer_inr", buffer),
                *_driver_evidence(sts),
            ),
        )
    ]


def buffer_breach_alerts(projection: Projection, sts: SafeToSpend) -> list[Alert]:
    lowest_u, buffer = sts.min_unencumbered_balance_inr, sts.safety_buffer_inr
    if sts.min_liquid_balance_inr < 0 or lowest_u >= buffer:
        return []
    gap, when = buffer - lowest_u, sts.binding_trough_date
    return [
        Alert(
            alert_key="BUFFER_BREACH:aggregate",
            category="BUFFER_BREACH",
            severity="WARNING",
            title="Projected to dip below your safety buffer",
            explanation=(
                f"Unencumbered cash (cash minus savings earmarks) is projected to fall to "
                f"{format_rupees(lowest_u)} on {format_day(when)}, {format_rupees(gap)} below "
                f"your {format_rupees(buffer)} safety buffer. Liquid cash stays at or above "
                f"{format_rupees(ZERO)} through the next {_days(projection.params.horizon_days)}."
            ),
            action_hint=(
                f"Open the Overview tab to see the outflows and savings earmarks dated on or "
                f"before {format_day(when)}."
            ),
            relevant_date=when,
            amount_inr=gap,
            evidence=(
                _inr("min_unencumbered_balance_inr", lowest_u),
                _day("binding_trough_date", when),
                _inr("safety_buffer_inr", buffer),
                _inr("shortfall_below_buffer_inr", gap),
                _inr("min_liquid_balance_inr", sts.min_liquid_balance_inr),
                *_driver_evidence(sts),
            ),
        )
    ]


def horizon_cliff_alerts(projection: Projection, sts: SafeToSpend) -> list[Alert]:
    cliff = sts.horizon_cliff
    if not cliff.triggered or cliff.cliff_date is None:
        return []
    horizon, buffer = projection.params.horizon_days, sts.safety_buffer_inr
    after = cliff.projected_unencumbered_after_sts_inr
    gap = buffer - after
    if sts.safe_to_spend_inr > 0:
        consequence = (
            f"Spending today's full Safe-to-Spend of {format_rupees(sts.safe_to_spend_inr)} "
            f"would leave {format_rupees(after)} that day, {format_rupees(gap)} below your "
            f"{format_rupees(buffer)} safety buffer."
        )
    else:
        consequence = (
            f"That is lower than any day within the horizon and {format_rupees(gap)} below "
            f"your {format_rupees(buffer)} safety buffer."
        )
    return [
        Alert(
            alert_key="HORIZON_CLIFF:aggregate",
            category="HORIZON_CLIFF",
            severity="WARNING",
            title=f"Cash dip just past your {horizon}-day horizon",
            explanation=(
                f"Unencumbered cash is projected to drop to "
                f"{format_rupees(cliff.lookahead_min_unencumbered_inr)} on "
                f"{format_day(cliff.cliff_date)}, just after your {horizon}-day horizon ends. "
                f"{consequence}"
            ),
            action_hint=(
                f"Open the Overview tab and review what falls due between "
                f"{format_day(cliff.lookahead_start_date)} and "
                f"{format_day(cliff.lookahead_end_date)}; the amount safe to spend including "
                f"those days is {format_rupees(cliff.cliff_safe_sts_inr)}."
            ),
            relevant_date=cliff.cliff_date,
            amount_inr=gap,
            evidence=(
                _day("cliff_date", cliff.cliff_date),
                _inr("lookahead_min_unencumbered_inr", cliff.lookahead_min_unencumbered_inr),
                _inr("safe_to_spend_inr", sts.safe_to_spend_inr),
                _inr("projected_unencumbered_after_sts_inr", after),
                _inr("cliff_safe_sts_inr", cliff.cliff_safe_sts_inr),
                _inr("safety_buffer_inr", buffer),
                _inr("shortfall_below_buffer_inr", gap),
                _day("lookahead_start_date", cliff.lookahead_start_date),
                _day("lookahead_end_date", cliff.lookahead_end_date),
            ),
        )
    ]


# --- Per-account and per-day alerts -------------------------------------------------------------


def account_shortfall_alerts(projection: Projection) -> list[Alert]:
    horizon = projection.params.horizon_days
    alerts = []
    for account in projection.accounts:
        if not account.has_account_shortfall:
            continue
        lowest, when = account.min_projected_liquid_balance_inr, account.min_balance_date
        alerts.append(
            Alert(
                alert_key=f"ACCOUNT_SHORTFALL:{account.account_id}",
                category="ACCOUNT_SHORTFALL",
                severity="CRITICAL",
                title=f"{account.name} projected below {format_rupees(ZERO)}",
                explanation=(
                    f"{account.name} is projected to reach {format_rupees(lowest)} on "
                    f"{format_day(when)}, within the next {_days(horizon)}. Each account is "
                    f"checked on its own, so this shows even when your combined balance stays "
                    f"positive."
                ),
                action_hint=(
                    f"Check the balance snapshot of {account.name} in the Accounts & Balances "
                    f"tab and the bills scheduled on it in the Recurring tab."
                ),
                relevant_date=when,
                amount_inr=-lowest,
                evidence=(
                    _ref("account_id", account.account_id),
                    _text("account_name", account.name),
                    _inr("min_projected_liquid_balance_inr", lowest),
                    _day("min_balance_date", when),
                    _inr("current_liquid_balance_inr", account.current_liquid_balance_inr),
                    _inr("shortfall_inr", -lowest),
                ),
            )
        )
    return alerts


def same_day_collision_alerts(projection: Projection) -> list[Alert]:
    buffer = projection.params.safety_buffer_inr
    alerts = []
    for point in projection.horizon_points:
        if not point.same_day_collision:
            continue
        gap, when = buffer - point.trough_unencumbered_inr, format_day(point.date)
        alerts.append(
            Alert(
                alert_key=f"SAME_DAY_COLLISION:{point.date.isoformat()}",
                category="SAME_DAY_COLLISION",
                severity="WARNING",
                title=f"Dip below your buffer before income on {when}",
                explanation=(
                    f"On {when}, {format_rupees(point.outflows_inr)} goes out before "
                    f"{format_rupees(point.inflows_inr)} comes in, so unencumbered cash dips to "
                    f"{format_rupees(point.trough_unencumbered_inr)}, {format_rupees(gap)} below "
                    f"your {format_rupees(buffer)} safety buffer. It closes the day at "
                    f"{format_rupees(point.closing_unencumbered_inr)} only because the income "
                    f"is counted."
                ),
                action_hint=(
                    "Check the expected dates of the bills and income due that day under "
                    "Upcoming & overdue in the Recurring tab."
                ),
                relevant_date=point.date,
                amount_inr=gap,
                evidence=(
                    _day("date", point.date),
                    _inr("outflows_inr", point.outflows_inr),
                    _inr("inflows_inr", point.inflows_inr),
                    _inr("trough_unencumbered_inr", point.trough_unencumbered_inr),
                    _inr("closing_unencumbered_inr", point.closing_unencumbered_inr),
                    _inr("safety_buffer_inr", buffer),
                    _inr("shortfall_below_buffer_inr", gap),
                ),
            )
        )
    return alerts


def _stale_alert(account: AccountProjection, snapshot_date: date | None) -> Alert | None:
    status, age = account.freshness_status, account.snapshot_age_days
    if account.missing_snapshot:
        severity: AlertSeverity = "WARNING"
        title = f"No balance recorded for {account.name}"
        explanation = (
            f"{account.name} has no balance snapshot yet, so its projection starts from "
            f"{format_rupees(ZERO)} and counts only the transactions recorded on it."
        )
    elif status in ("WARNING", "CRITICAL") and age is not None and snapshot_date is not None:
        severity = "CRITICAL" if status == "CRITICAL" else "WARNING"
        title = f"Balance for {account.name} is {_days(age)} old"
        explanation = (
            f"The latest balance snapshot for {account.name} is dated "
            f"{format_day(snapshot_date)} and is {_days(age)} old. Balances 7 or more days old "
            f"are stale, and 30 or more days old are critical."
        )
    else:
        return None
    return Alert(
        alert_key=f"STALE_SNAPSHOT:{account.account_id}",
        category="STALE_SNAPSHOT",
        severity=severity,
        title=title,
        explanation=explanation,
        action_hint=f"Record the current balance of {account.name} in the Accounts & Balances tab.",
        relevant_date=snapshot_date,
        amount_inr=None,
        evidence=(
            _ref("account_id", account.account_id),
            _text("account_name", account.name),
            _text("freshness_status", status),
            _flag("missing_snapshot", value=account.missing_snapshot),
            _int("snapshot_age_days", age),
            _ref("anchor_snapshot_id", account.anchor_snapshot_id),
            _day("snapshot_date", snapshot_date),
        ),
    )


def stale_snapshot_alerts(projection: Projection, inputs: CashflowInputs) -> list[Alert]:
    snapshot_dates = {s.id: s.snapshot_date for s in inputs.snapshots}
    alerts = []
    for account in projection.accounts:
        anchor_id = account.anchor_snapshot_id
        alert = _stale_alert(account, None if anchor_id is None else snapshot_dates.get(anchor_id))
        if alert is not None:
            alerts.append(alert)
    return alerts


# --- Occurrence alerts --------------------------------------------------------------------------


def _pending_on_active(projection: Projection, inputs: CashflowInputs) -> list[OccurrenceInput]:
    active = {account.account_id for account in projection.accounts}
    return [o for o in inputs.occurrences if o.status == "PENDING" and o.account_id in active]


def _overdue_alert(occurrence: OccurrenceInput, d0: date, account_name: str) -> Alert | None:
    days_late = (d0 - occurrence.expected_date).days
    if days_late < 1:
        return None
    amount, expected = occurrence.expected_amount_inr, format_day(occurrence.expected_date)
    lead = (
        f"{occurrence.title} for {format_rupees(amount)} was expected on {expected} and is "
        f"{_days(days_late)} overdue."
    )
    if occurrence.occurrence_type == "EXPENSE":
        category: AlertCategory = "OVERDUE_BILL"
        severity: AlertSeverity = (
            "CRITICAL" if days_late > OVERDUE_CRITICAL_AFTER_DAYS else "WARNING"
        )
        title = f"Overdue bill: {occurrence.title}"
        explanation = (
            f"{lead} The projection counts it as due today until it is settled or skipped."
        )
        hint = (
            "Match its transaction, mark it settled manually, or skip it under Upcoming & "
            "overdue in the Recurring tab."
        )
    elif occurrence.occurrence_type == "INCOME":
        category = "OVERDUE_INCOME"
        severity = "INFO"
        title = f"Income not received: {occurrence.title}"
        explanation = f"{lead} It is left out of the projection until it is posted or settled."
        hint = (
            "If it arrived, match its transaction or mark it settled manually under Upcoming & "
            "overdue in the Recurring tab; if it will not arrive, skip it."
        )
    else:
        return None
    return Alert(
        alert_key=f"{category}:{occurrence.id}",
        category=category,
        severity=severity,
        title=title,
        explanation=explanation,
        action_hint=hint,
        relevant_date=occurrence.expected_date,
        amount_inr=amount,
        evidence=(
            _ref("occurrence_id", occurrence.id),
            _ref("account_id", occurrence.account_id),
            _text("account_name", account_name),
            _text("title", occurrence.title),
            _day("expected_date", occurrence.expected_date),
            _inr("expected_amount_inr", amount),
            _int("days_overdue", days_late),
        ),
    )


def overdue_alerts(projection: Projection, inputs: CashflowInputs) -> list[Alert]:
    names = {account.account_id: account.name for account in projection.accounts}
    alerts = []
    for occurrence in _pending_on_active(projection, inputs):
        alert = _overdue_alert(occurrence, projection.d0, names[occurrence.account_id])
        if alert is not None:
            alerts.append(alert)
    return alerts


# --- Potential double counts ----------------------------------------------------------------


def ambiguous_transaction_alerts(projection: Projection, inputs: CashflowInputs) -> list[Alert]:
    """(a) Same-day untimed transactions the anchor may already contain (ADR-0001)."""
    transactions = {t.id: t for t in inputs.transactions}
    alerts = []
    for account in projection.accounts:
        for txn_id in account.ambiguous_same_day_txn_ids:
            txn = transactions[txn_id]
            when = format_day(txn.txn_date)
            alerts.append(
                Alert(
                    alert_key=f"POTENTIAL_DOUBLE_COUNT:transaction:{txn.id}",
                    category="POTENTIAL_DOUBLE_COUNT",
                    severity="WARNING",
                    title=f"Untimed transaction on a snapshot day: {txn.title}",
                    explanation=(
                        f"{txn.title} for {format_rupees(txn.amount_inr)} on {when} has no time "
                        f"and falls on the same day as the timestamped balance snapshot of "
                        f"{account.name}, so it is left out in case the snapshot already "
                        f"contains it. If the snapshot does not contain it, the projection is "
                        f"missing it."
                    ),
                    action_hint=(
                        f"Check whether the {account.name} balance recorded on {when} already "
                        f"includes this transaction, then record a new balance snapshot for "
                        f"{account.name} in the Accounts & Balances tab."
                    ),
                    relevant_date=txn.txn_date,
                    amount_inr=txn.amount_inr,
                    evidence=(
                        _text("reason", AMBIGUOUS_SAME_DAY_TXN),
                        _ref("account_id", account.account_id),
                        _text("account_name", account.name),
                        _ref("transaction_id", txn.id),
                        _text("transaction_title", txn.title),
                        _ref("snapshot_id", account.anchor_snapshot_id),
                        _day("txn_date", txn.txn_date),
                        _inr("amount_inr", txn.amount_inr),
                    ),
                )
            )
    return alerts


def _transaction_facts(txn: LedgerTransaction) -> TransactionFacts:
    return TransactionFacts(
        transaction_id=txn.id,
        txn_type=txn.txn_type,
        status=txn.status,
        transfer_id=txn.transfer_id,
        txn_date=txn.txn_date,
        amount_inr=txn.amount_inr,
        account_id=txn.account_id,
        category_id=txn.category_id,
        merchant_or_title=txn.title,
    )


def _duplicate_alert(occurrence: OccurrenceInput, txn: LedgerTransaction, score: int) -> Alert:
    expected = format_day(occurrence.expected_date)
    if occurrence.occurrence_type == "EXPENSE":
        consequence = "If they are the same payment, the projection counts it twice."
    else:
        consequence = "If they are the same income, the pending occurrence can count it again."
    return Alert(
        alert_key=f"POTENTIAL_DOUBLE_COUNT:occurrence:{occurrence.id}",
        category="POTENTIAL_DOUBLE_COUNT",
        severity="WARNING",
        title=f"Possible double count: {occurrence.title}",
        explanation=(
            f"Pending {occurrence.title} for {format_rupees(occurrence.expected_amount_inr)} on "
            f"{expected} matches {txn.title} for {format_rupees(txn.amount_inr)} on "
            f"{format_day(txn.txn_date)}, a transaction no occurrence is linked to (match score "
            f"{score} of 100). {consequence}"
        ),
        action_hint=(
            f"Open Match transaction for {occurrence.title} under Upcoming & overdue in the "
            f"Recurring tab and settle it with this transaction if they are the same."
        ),
        relevant_date=occurrence.expected_date,
        amount_inr=occurrence.expected_amount_inr,
        evidence=(
            _text("reason", LIKELY_DUPLICATE_OCCURRENCE),
            _ref("occurrence_id", occurrence.id),
            _ref("transaction_id", txn.id),
            _ref("account_id", occurrence.account_id),
            _text("occurrence_title", occurrence.title),
            _text("transaction_title", txn.title),
            _int("match_score", score),
            _day("expected_date", occurrence.expected_date),
            _day("txn_date", txn.txn_date),
            _inr("expected_amount_inr", occurrence.expected_amount_inr),
            _inr("txn_amount_inr", txn.amount_inr),
        ),
    )


def likely_duplicate_alerts(
    projection: Projection, inputs: CashflowInputs, extra: AlertInputs
) -> list[Alert]:
    """(b) A pending occurrence that an unlinked transaction very probably already settled."""
    by_account: defaultdict[UUID, list[LedgerTransaction]] = defaultdict(list)
    for txn in extra.ledger_transactions:
        if txn.id not in extra.matched_transaction_ids:
            by_account[txn.account_id].append(txn)
    by_id = {txn.id: txn for txn in extra.ledger_transactions}
    window = timedelta(days=MATCH_WINDOW_DAYS)
    alerts = []
    for occurrence in _pending_on_active(projection, inputs):
        facts = OccurrenceFacts(
            occurrence_type=occurrence.occurrence_type,
            expected_date=occurrence.expected_date,
            expected_amount_inr=occurrence.expected_amount_inr,
            account_id=occurrence.account_id,
            category_id=extra.occurrence_category_ids.get(occurrence.id),
            title=occurrence.title,
        )
        nearby = (
            _transaction_facts(txn)
            for txn in by_account[occurrence.account_id]
            if abs(txn.txn_date - occurrence.expected_date) <= window
        )
        ranked = rank_candidates(facts, nearby)
        if ranked and ranked[0].score >= DOUBLE_COUNT_MIN_SCORE:
            best = ranked[0]
            alerts.append(_duplicate_alert(occurrence, by_id[best.transaction_id], best.score))
    return alerts


# --- Budget pace ------------------------------------------------------------------------------


def budget_spent(
    category_id: UUID, transactions: Iterable[LedgerTransaction], month_start: date, d0: date
) -> Decimal:
    """Milestone 5's spend rule (EXPENSE minus REFUND, non-voided) from month start to ``d0``."""
    spent = ZERO
    for txn in transactions:
        if (
            txn.category_id != category_id
            or txn.status == "VOIDED"
            or not month_start <= txn.txn_date <= d0
        ):
            continue
        if txn.txn_type == "EXPENSE":
            spent += txn.amount_inr
        elif txn.txn_type == "REFUND":
            spent -= txn.amount_inr
    return spent


@dataclass(frozen=True, slots=True)
class BudgetPace:
    budget: BudgetInput
    spent_inr: Decimal
    remaining_inr: Decimal
    spent_pct: Decimal
    projected_month_end_inr: Decimal
    day_of_month: int
    days_in_month: int
    ahead_of_pace: bool  # spent * days_in_month > limit * day_of_month (exact, not rounded)
    severity: AlertSeverity | None


def budget_pace(budget: BudgetInput, spent: Decimal, d0: date) -> BudgetPace:
    limit = budget.limit_inr
    day_of_month, days_in_month = d0.day, calendar.monthrange(d0.year, d0.month)[1]
    spent_pct = (spent * 100 / limit).quantize(HUNDREDTH, rounding=ROUND_HALF_UP)
    projected = (spent * days_in_month / day_of_month).quantize(HUNDREDTH, rounding=ROUND_HALF_UP)
    ahead = spent * days_in_month > limit * day_of_month
    severity: AlertSeverity | None = None
    if spent >= limit:
        severity = "CRITICAL"
    elif spent_pct >= BUDGET_WARNING_PCT or (
        day_of_month >= BUDGET_PACE_FROM_DAY and spent_pct >= BUDGET_PACE_MIN_PCT and ahead
    ):
        severity = "WARNING"
    return BudgetPace(
        budget=budget,
        spent_inr=spent,
        remaining_inr=limit - spent,
        spent_pct=spent_pct,
        projected_month_end_inr=projected,
        day_of_month=day_of_month,
        days_in_month=days_in_month,
        ahead_of_pace=ahead,
        severity=severity,
    )


def _budget_text(pace: BudgetPace) -> tuple[str, str]:
    budget, spent, limit = pace.budget, pace.spent_inr, pace.budget.limit_inr
    name = budget.category_name
    lead = (
        f"You have spent {format_rupees(spent)} of your {format_rupees(limit)} {name} budget "
        f"for {format_month(budget.month_start)} ({pace.spent_pct}%) as of day "
        f"{pace.day_of_month} of {pace.days_in_month}."
    )
    if spent > limit:
        return f"{name} budget exceeded", f"{lead} That is {format_rupees(spent - limit)} over."
    if spent == limit:
        return f"{name} budget fully used", f"{lead} Nothing is left for the rest of the month."
    title = (
        f"{name} budget {pace.spent_pct}% used"
        if pace.spent_pct >= BUDGET_WARNING_PCT
        else f"{name} spending ahead of pace"
    )
    if pace.ahead_of_pace:
        detail = (
            f"At this pace the month would end at {format_rupees(pace.projected_month_end_inr)}, "
            f"above the limit."
        )
    else:
        detail = f"{format_rupees(pace.remaining_inr)} is left this month."
    return title, f"{lead} {detail}"


def budget_pace_alerts(projection: Projection, extra: AlertInputs) -> list[Alert]:
    d0 = projection.d0
    month_start = d0.replace(day=1)
    alerts = []
    for budget in extra.budgets:
        if budget.month_start != month_start or budget.limit_inr <= 0:
            continue
        spent = budget_spent(budget.category_id, extra.ledger_transactions, month_start, d0)
        pace = budget_pace(budget, spent, d0)
        if pace.severity is None:
            continue
        title, explanation = _budget_text(pace)
        alerts.append(
            Alert(
                alert_key=f"BUDGET_PACE:{budget.budget_id}",
                category="BUDGET_PACE",
                severity=pace.severity,
                title=title,
                explanation=explanation,
                action_hint=(
                    f"Review this month's {budget.category_name} transactions in the "
                    f"Transactions tab and the limit in the Budgets tab."
                ),
                relevant_date=None,
                amount_inr=spent,
                evidence=(
                    _ref("budget_id", budget.budget_id),
                    _ref("category_id", budget.category_id),
                    _text("category_name", budget.category_name),
                    Evidence("month", "MONTH", budget.month_start),
                    _inr("limit_inr", budget.limit_inr),
                    _inr("spent_inr", spent),
                    _inr("remaining_inr", pace.remaining_inr),
                    Evidence("spent_pct", "PERCENT", pace.spent_pct),
                    _inr("projected_month_end_inr", pace.projected_month_end_inr),
                    _int("day_of_month", pace.day_of_month),
                    _int("days_in_month", pace.days_in_month),
                ),
            )
        )
    return alerts


# --- Entry point ------------------------------------------------------------------------------


def summarize(alerts: Sequence[Alert]) -> AlertsSummary:
    def count(severity: AlertSeverity) -> int:
        return sum(1 for alert in alerts if alert.severity == severity)

    return AlertsSummary(
        total_count=len(alerts),
        critical_count=count("CRITICAL"),
        warning_count=count("WARNING"),
        info_count=count("INFO"),
        by_category={c: sum(1 for a in alerts if a.category == c) for c in ALERT_CATEGORIES},
    )


def evaluate_alerts(
    projection: Projection,
    sts: SafeToSpend,
    inputs: CashflowInputs,
    extra: AlertInputs | None = None,
) -> AlertsReport:
    """Every alert for one projection, in the deterministic report order."""
    extra = extra or AlertInputs()
    alerts = [
        *shortfall_alerts(projection, sts),
        *buffer_breach_alerts(projection, sts),
        *horizon_cliff_alerts(projection, sts),
        *account_shortfall_alerts(projection),
        *same_day_collision_alerts(projection),
        *stale_snapshot_alerts(projection, inputs),
        *overdue_alerts(projection, inputs),
        *ambiguous_transaction_alerts(projection, inputs),
        *likely_duplicate_alerts(projection, inputs, extra),
        *budget_pace_alerts(projection, extra),
    ]
    alerts.sort(key=_sort_key)
    return AlertsReport(summary=summarize(alerts), alerts=tuple(alerts))
