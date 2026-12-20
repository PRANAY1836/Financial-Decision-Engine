"""Pure Financial Early Warning Alerts (M9): every category, its thresholds and the order.

The clock is pinned as in the M7 tests: ``AS_OF`` = 2026-03-15 06:00 UTC =
11:30 in Asia/Kolkata, so ``d0`` = 2026-03-15 (day 15 of a 31-day month).
Each scenario runs the real M7 projection and Safe-to-Spend first, then
:func:`evaluate_alerts`; every expected figure is worked out by hand in the
comment next to it.
"""

from __future__ import annotations

import ast
import inspect
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.domain import alerts as alerts_module
from app.domain.alerts import (
    ALERT_CATEGORIES,
    MATCH_WINDOW_DAYS,
    Alert,
    AlertInputs,
    AlertsReport,
    BudgetInput,
    LedgerTransaction,
    budget_pace,
    budget_spent,
    evaluate_alerts,
    format_day,
    format_month,
    format_rupees,
)
from app.domain.cashflow import (
    AccountInput,
    CashflowInputs,
    DecisionInput,
    EarmarkInput,
    IncomeCertaintyMode,
    OccurrenceInput,
    ProjectionParams,
    SnapshotInput,
    TransactionInput,
    project,
)
from app.domain.reconciliation import OccurrenceFacts, TransactionFacts, score_transaction
from app.domain.sts import compute_sts
from app.services.occurrences import CANDIDATE_WINDOW_DAYS
from app.services.snapshots import normalize_boundary

TZ = "Asia/Kolkata"
AS_OF = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
D0 = date(2026, 3, 15)
SNAP_DAY = date(2026, 3, 10)
MARCH = date(2026, 3, 1)
D = Decimal

_ids = iter(range(1, 1_000_000))


def uid() -> uuid.UUID:
    return uuid.UUID(int=next(_ids))


A = uuid.UUID(int=10_001)
B = uuid.UUID(int=10_002)
GROCERIES = uuid.UUID(int=20_001)
UTILITIES = uuid.UUID(int=20_002)


def day(offset: int) -> date:
    return D0 + timedelta(days=offset)


def params(
    *,
    horizon: int = 30,
    certainty: IncomeCertaintyMode = "CONFIRMED_ONLY",
    buffer: str = "0.00",
    as_of: datetime = AS_OF,
) -> ProjectionParams:
    return ProjectionParams(
        as_of=as_of,
        profile_timezone=TZ,
        horizon_days=horizon,
        income_certainty=certainty,
        safety_buffer_inr=D(buffer),
    )


def account(account_id: uuid.UUID = A, *, archived: bool = False) -> AccountInput:
    return AccountInput(account_id, f"acct-{account_id.int}", "BANK_SAVINGS", archived)


def snapshot(
    balance: str,
    mode: str = "END_OF_DAY",
    snapshot_date: date = SNAP_DAY,
    *,
    account_id: uuid.UUID = A,
    time_at: datetime | None = None,
) -> SnapshotInput:
    boundary = normalize_boundary(
        snapshot_date=snapshot_date,
        boundary_mode=mode,  # type: ignore[arg-type]
        snapshot_time_at=time_at,
        snapshot_timezone=TZ,
    )
    return SnapshotInput(
        id=uid(),
        account_id=account_id,
        balance_inr=D(balance),
        boundary_mode=mode,
        cutoff_rank=boundary.cutoff_rank,
        snapshot_date=snapshot_date,
        normalized_effective_at=boundary.normalized_effective_at,
        created_at=AS_OF - timedelta(days=1),
    )


def txn(amount: str, txn_date: date, *, title: str = "Shop") -> TransactionInput:
    return TransactionInput(
        id=uid(),
        account_id=A,
        direction="DEBIT",
        amount_inr=D(amount),
        txn_date=txn_date,
        status="POSTED",
        title=title,
    )


def expense(
    amount: str,
    expected: date,
    *,
    title: str = "Rent",
    status: str = "PENDING",
    account_id: uuid.UUID = A,
    settled_date: date | None = None,
) -> OccurrenceInput:
    return OccurrenceInput(
        id=uid(),
        account_id=account_id,
        title=title,
        occurrence_type="EXPENSE",
        expected_date=expected,
        expected_amount_inr=D(amount),
        status=status,
        settled_date=settled_date,
        settled_amount_inr=D(amount) if settled_date else None,
    )


def income(
    amount: str,
    expected: date,
    certainty: str = "CONFIRMED",
    *,
    title: str = "Salary",
    account_id: uuid.UUID = A,
) -> OccurrenceInput:
    return OccurrenceInput(
        id=uid(),
        account_id=account_id,
        title=title,
        occurrence_type="INCOME",
        expected_date=expected,
        expected_amount_inr=D(amount),
        status="PENDING",
        certainty=certainty,
    )


def earmark(amount: str, allocation_date: date) -> EarmarkInput:
    return EarmarkInput(
        id=uid(),
        goal_id=uid(),
        goal_name="Emergency fund",
        allocation_date=allocation_date,
        amount_inr=D(amount),
        status="PLANNED",
        goal_archived=False,
    )


def ledger(
    amount: str,
    txn_date: date,
    *,
    txn_type: str = "EXPENSE",
    status: str = "POSTED",
    account_id: uuid.UUID = A,
    category_id: uuid.UUID | None = None,
    transfer_id: uuid.UUID | None = None,
    title: str = "Shop",
) -> LedgerTransaction:
    return LedgerTransaction(
        id=uid(),
        account_id=account_id,
        category_id=category_id,
        txn_type=txn_type,
        status=status,
        transfer_id=transfer_id,
        txn_date=txn_date,
        amount_inr=D(amount),
        title=title,
    )


def budget(limit: str = "10000.00", month_start: date = MARCH) -> BudgetInput:
    return BudgetInput(
        budget_id=uid(),
        category_id=GROCERIES,
        category_name="Groceries",
        month_start=month_start,
        limit_inr=D(limit),
    )


def evaluate(
    p: ProjectionParams | None = None, extra: AlertInputs | None = None, **inputs: Any
) -> AlertsReport:
    inputs.setdefault("accounts", [account()])
    cash = CashflowInputs(**inputs)
    projection = project(cash, p or params())
    return evaluate_alerts(projection, compute_sts(projection), cash, extra)


def of(report: AlertsReport, category: str) -> list[Alert]:
    return [alert for alert in report.alerts if alert.category == category]


def only(report: AlertsReport, category: str) -> Alert:
    found = of(report, category)
    assert len(found) == 1, [a.alert_key for a in report.alerts]
    return found[0]


def evidence(alert: Alert) -> dict[str, Any]:
    return {item.key: item.value for item in alert.evidence}


# --- Healthy profile, formatting and purity ----------------------------------------------------


def test_a_healthy_profile_has_no_alerts_and_every_category_counts_zero() -> None:
    report = evaluate(params(buffer="1000.00"), snapshots=[snapshot("50000.00")])
    assert report.alerts == ()
    summary = report.summary
    assert (summary.total_count, summary.critical_count) == (0, 0)
    assert (summary.warning_count, summary.info_count) == (0, 0)
    assert list(summary.by_category) == list(ALERT_CATEGORIES)
    assert set(summary.by_category.values()) == {0}


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        ("0.00", "₹0.00"),
        ("-0.00", "₹0.00"),
        ("0.5", "₹0.50"),
        ("999.99", "₹999.99"),
        ("1000", "₹1,000.00"),
        ("100000.00", "₹1,00,000.00"),
        ("1234567.5", "₹12,34,567.50"),
        ("-500", "-₹500.00"),
        ("-125000.05", "-₹1,25,000.05"),
    ],
)
def test_rupees_use_en_in_grouping_and_two_decimals(amount: str, text: str) -> None:
    assert format_rupees(D(amount)) == text


def test_dates_and_months_read_like_the_frontend() -> None:
    assert format_day(date(2026, 9, 5)) == "5 Sep 2026"
    assert format_day(D0) == "15 Mar 2026"
    assert format_month(MARCH) == "March 2026"


def test_the_engine_has_no_floats_and_no_clock() -> None:
    tree = ast.parse(inspect.getsource(alerts_module))
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    constants = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, float)
    ]
    assert "float" not in names
    assert constants == []
    assert not {"now", "today", "utcnow"} & attributes


def test_the_match_window_is_the_m5_candidate_window() -> None:
    assert MATCH_WINDOW_DAYS == CANDIDATE_WINDOW_DAYS == 31


# --- 1-2. SHORTFALL and BUFFER_BREACH -------------------------------------------------------


def test_shortfall_cites_the_lowest_liquid_day_and_its_drivers() -> None:
    # 1,000.00 - Rent 1,500.00 on 20 Mar = -500.00 (L and U alike: no earmarks).
    report = evaluate(
        params(buffer="200.00"),
        snapshots=[snapshot("1000.00")],
        occurrences=[expense("1500.00", day(5))],
    )
    alert = only(report, "SHORTFALL")
    assert alert.alert_key == "SHORTFALL:aggregate"
    assert alert.severity == "CRITICAL"
    assert alert.title == "Cash shortfall projected"
    assert alert.explanation == (
        "Liquid cash across your active accounts is projected to fall to -₹500.00 on "
        "20 Mar 2026, within the next 30 days. Unencumbered cash bottoms out at -₹500.00 "
        "against your ₹200.00 safety buffer."
    )
    assert alert.relevant_date == day(5)
    assert alert.amount_inr == D("500.00")
    assert evidence(alert) == {
        "min_liquid_balance_inr": D("-500.00"),
        "min_liquid_date": day(5),
        "shortfall_inr": D("500.00"),
        "min_unencumbered_balance_inr": D("-500.00"),
        "binding_trough_date": day(5),
        "safety_buffer_inr": D("200.00"),
        "binding_driver_1_title": "Rent",
        "binding_driver_1_amount_inr": D("1500.00"),
    }
    assert [i.kind for i in alert.evidence[:3]] == ["INR", "DATE", "INR"]
    assert of(report, "BUFFER_BREACH") == []


def test_shortfall_evidence_lists_at_most_three_drivers_largest_first() -> None:
    bills = [expense(amount, day(2), title=f"Bill {amount}") for amount in ("10", "40", "30", "20")]
    report = evaluate(snapshots=[snapshot("50.00")], occurrences=bills)
    facts = evidence(only(report, "SHORTFALL"))  # 50 - 100 = -50.00 on 17 Mar
    assert facts["min_liquid_balance_inr"] == D("-50.00")
    assert [facts[f"binding_driver_{n}_title"] for n in (1, 2, 3)] == [
        "Bill 40",
        "Bill 30",
        "Bill 20",
    ]
    assert "binding_driver_4_title" not in facts


def test_buffer_breach_when_cash_stays_positive_but_dips_below_the_buffer() -> None:
    # 1,000.00 - 900.00 = 100.00 on 20 Mar: L >= 0, U 100.00 < buffer 200.00 by 100.00.
    report = evaluate(
        params(buffer="200.00"),
        snapshots=[snapshot("1000.00")],
        occurrences=[expense("900.00", day(5))],
    )
    alert = only(report, "BUFFER_BREACH")
    assert alert.alert_key == "BUFFER_BREACH:aggregate"
    assert alert.severity == "WARNING"
    assert alert.title == "Projected to dip below your safety buffer"
    assert alert.explanation == (
        "Unencumbered cash (cash minus savings earmarks) is projected to fall to ₹100.00 on "
        "20 Mar 2026, ₹100.00 below your ₹200.00 safety buffer. Liquid cash stays at or above "
        "₹0.00 through the next 30 days."
    )
    assert alert.action_hint == (
        "Open the Overview tab to see the outflows and savings earmarks dated on or before "
        "20 Mar 2026."
    )
    assert alert.amount_inr == D("100.00")
    facts = evidence(alert)
    assert facts["min_unencumbered_balance_inr"] == D("100.00")
    assert facts["binding_trough_date"] == day(5)
    assert facts["safety_buffer_inr"] == D("200.00")
    assert facts["shortfall_below_buffer_inr"] == D("100.00")
    assert of(report, "SHORTFALL") == []


def test_an_earmark_alone_can_breach_the_buffer_without_a_cash_shortfall() -> None:
    # L stays 1,000.00; U = 1,000.00 - 1,200.00 = -200.00 from 18 Mar; buffer 0.00.
    report = evaluate(snapshots=[snapshot("1000.00")], earmarks=[earmark("1200.00", day(3))])
    alert = only(report, "BUFFER_BREACH")
    assert alert.amount_inr == D("200.00")
    assert evidence(alert)["min_liquid_balance_inr"] == D("1000.00")
    assert evidence(alert)["binding_driver_1_amount_inr"] == D("1200.00")
    assert of(report, "SHORTFALL") == []
    assert of(report, "ACCOUNT_SHORTFALL") == []  # earmarks never move cash


@pytest.mark.parametrize(
    ("bill", "buffer", "expected"),
    [
        ("1500.00", "200.00", ["SHORTFALL"]),  # L -500.00
        ("1000.01", "0.00", ["SHORTFALL"]),  # L -0.01
        ("1000.00", "0.00", []),  # L 0.00, U 0.00 is not below a 0.00 buffer
        ("1000.00", "0.01", ["BUFFER_BREACH"]),  # U 0.00 < 0.01
        ("900.00", "200.00", ["BUFFER_BREACH"]),  # U 100.00 < 200.00
        ("800.00", "200.00", []),  # U 200.00 == buffer
    ],
)
def test_shortfall_and_buffer_breach_are_mutually_exclusive(
    bill: str, buffer: str, expected: list[str]
) -> None:
    report = evaluate(
        params(buffer=buffer),
        snapshots=[snapshot("1000.00")],
        occurrences=[expense(bill, day(5))],
    )
    found = [a.category for a in report.alerts if a.category in ("SHORTFALL", "BUFFER_BREACH")]
    assert found == expected


# --- 3. HORIZON_CLIFF -----------------------------------------------------------------------------


def test_horizon_cliff_quotes_the_lookahead_trough_and_the_cliff_safe_amount() -> None:
    # Horizon 7: U stays 10,000.00, STS = 10,000.00 - 1,000.00 = 9,000.00. Insurance 6,000.00
    # on 25 Mar (day 10, in the 23-29 Mar lookahead) -> trough 4,000.00; after spending STS:
    # 4,000.00 - 9,000.00 = -5,000.00, which is 6,000.00 below the buffer; cliff-safe
    # STS = min(10,000.00, 4,000.00) - 1,000.00 = 3,000.00.
    report = evaluate(
        params(horizon=7, buffer="1000.00"),
        snapshots=[snapshot("10000.00")],
        occurrences=[expense("6000.00", day(10), title="Insurance")],
    )
    alert = only(report, "HORIZON_CLIFF")
    assert [a.category for a in report.alerts] == ["HORIZON_CLIFF"]
    assert alert.alert_key == "HORIZON_CLIFF:aggregate"
    assert alert.severity == "WARNING"
    assert alert.title == "Cash dip just past your 7-day horizon"
    assert alert.explanation == (
        "Unencumbered cash is projected to drop to ₹4,000.00 on 25 Mar 2026, just after your "
        "7-day horizon ends. Spending today's full Safe-to-Spend of ₹9,000.00 would leave "
        "-₹5,000.00 that day, ₹6,000.00 below your ₹1,000.00 safety buffer."
    )
    assert alert.action_hint == (
        "Open the Overview tab and review what falls due between 23 Mar 2026 and 29 Mar 2026; "
        "the amount safe to spend including those days is ₹3,000.00."
    )
    assert alert.relevant_date == day(10)
    assert alert.amount_inr == D("6000.00")
    assert evidence(alert) == {
        "cliff_date": day(10),
        "lookahead_min_unencumbered_inr": D("4000.00"),
        "safe_to_spend_inr": D("9000.00"),
        "projected_unencumbered_after_sts_inr": D("-5000.00"),
        "cliff_safe_sts_inr": D("3000.00"),
        "safety_buffer_inr": D("1000.00"),
        "shortfall_below_buffer_inr": D("6000.00"),
        "lookahead_start_date": day(8),
        "lookahead_end_date": day(14),
    }


def test_horizon_cliff_wording_when_safe_to_spend_is_already_zero() -> None:
    # Buffer 2,000.00 > U 1,000.00: STS 0.00 and a buffer breach. Bill 5,000.00 on 25 Mar
    # -> lookahead trough -4,000.00 < 1,000.00 and < 2,000.00: 6,000.00 below the buffer.
    report = evaluate(
        params(horizon=7, buffer="2000.00"),
        snapshots=[snapshot("1000.00")],
        occurrences=[expense("5000.00", day(10))],
    )
    alert = only(report, "HORIZON_CLIFF")
    assert alert.explanation.endswith(
        "That is lower than any day within the horizon and ₹6,000.00 below your ₹2,000.00 "
        "safety buffer."
    )
    assert [a.category for a in report.alerts] == ["BUFFER_BREACH", "HORIZON_CLIFF"]


def test_no_horizon_cliff_when_the_dip_is_beyond_the_lookahead() -> None:
    report = evaluate(
        params(horizon=7, buffer="1000.00"),
        snapshots=[snapshot("10000.00")],
        occurrences=[expense("6000.00", day(15))],  # day 15 > lookahead end (day 14)
    )
    assert report.alerts == ()


# --- 4. ACCOUNT_SHORTFALL -----------------------------------------------------------------


def test_account_shortfall_shows_even_when_the_aggregate_stays_positive() -> None:
    # A: 100.00 - 600.00 = -500.00 on 18 Mar; A + B = 10,100.00 - 600.00 = 9,500.00.
    report = evaluate(
        accounts=[account(A), account(B)],
        snapshots=[snapshot("100.00"), snapshot("10000.00", account_id=B)],
        occurrences=[expense("600.00", day(3))],
    )
    assert [a.category for a in report.alerts] == ["ACCOUNT_SHORTFALL"]
    alert = report.alerts[0]
    assert alert.alert_key == f"ACCOUNT_SHORTFALL:{A}"
    assert alert.severity == "CRITICAL"
    assert alert.title == "acct-10001 projected below ₹0.00"
    assert alert.explanation == (
        "acct-10001 is projected to reach -₹500.00 on 18 Mar 2026, within the next 30 days. "
        "Each account is checked on its own, so this shows even when your combined balance "
        "stays positive."
    )
    assert alert.amount_inr == D("500.00")
    assert evidence(alert) == {
        "account_id": A,
        "account_name": "acct-10001",
        "min_projected_liquid_balance_inr": D("-500.00"),
        "min_balance_date": day(3),
        "current_liquid_balance_inr": D("100.00"),
        "shortfall_inr": D("500.00"),
    }


# --- 5. SAME_DAY_COLLISION ------------------------------------------------------------------------


def collision_inputs(certainty: str = "CONFIRMED", offset: int = 4) -> dict[str, Any]:
    # 19 Mar: opening 1,000.00, Rent 800.00 out, income 2,000.00 in -> trough 200.00 (300.00
    # below the 500.00 buffer), close 2,200.00.
    return {
        "snapshots": [snapshot("1000.00")],
        "occurrences": [
            expense("800.00", day(offset)),
            income("2000.00", day(offset), certainty),
        ],
    }


def test_same_day_collision_quotes_the_dip_and_the_close() -> None:
    report = evaluate(params(buffer="500.00"), **collision_inputs())
    alert = only(report, "SAME_DAY_COLLISION")
    assert alert.alert_key == "SAME_DAY_COLLISION:2026-03-19"
    assert alert.severity == "WARNING"
    assert alert.title == "Dip below your buffer before income on 19 Mar 2026"
    assert alert.explanation == (
        "On 19 Mar 2026, ₹800.00 goes out before ₹2,000.00 comes in, so unencumbered cash dips "
        "to ₹200.00, ₹300.00 below your ₹500.00 safety buffer. It closes the day at ₹2,200.00 "
        "only because the income is counted."
    )
    assert alert.amount_inr == D("300.00")
    assert evidence(alert) == {
        "date": day(4),
        "outflows_inr": D("800.00"),
        "inflows_inr": D("2000.00"),
        "trough_unencumbered_inr": D("200.00"),
        "closing_unencumbered_inr": D("2200.00"),
        "safety_buffer_inr": D("500.00"),
        "shortfall_below_buffer_inr": D("300.00"),
    }
    # The trough is also the horizon minimum, so the buffer breach is reported first.
    assert [a.category for a in report.alerts] == ["BUFFER_BREACH", "SAME_DAY_COLLISION"]


@pytest.mark.parametrize(
    ("certainty", "mode", "collides"),
    [
        ("ESTIMATED", "CONFIRMED_ONLY", False),  # the inflow is not counted at all
        ("ESTIMATED", "INCLUDE_ESTIMATED", True),
        ("CONFIRMED", "CONFIRMED_ONLY", True),
    ],
)
def test_same_day_collision_follows_the_income_certainty_mode(
    certainty: str, mode: IncomeCertaintyMode, collides: bool
) -> None:
    report = evaluate(params(buffer="500.00", certainty=mode), **collision_inputs(certainty))
    assert bool(of(report, "SAME_DAY_COLLISION")) is collides


def test_a_collision_in_the_lookahead_only_is_not_a_same_day_alert() -> None:
    report = evaluate(params(horizon=7, buffer="500.00"), **collision_inputs(offset=10))
    assert of(report, "SAME_DAY_COLLISION") == []


# --- 6. STALE_SNAPSHOT ----------------------------------------------------------------------


def test_a_missing_snapshot_is_a_warning() -> None:
    alert = only(evaluate(), "STALE_SNAPSHOT")
    assert alert.alert_key == f"STALE_SNAPSHOT:{A}"
    assert alert.severity == "WARNING"
    assert alert.title == "No balance recorded for acct-10001"
    assert alert.explanation == (
        "acct-10001 has no balance snapshot yet, so its projection starts from ₹0.00 and counts "
        "only the transactions recorded on it."
    )
    assert alert.action_hint == (
        "Record the current balance of acct-10001 in the Accounts & Balances tab."
    )
    assert alert.relevant_date is None
    assert alert.amount_inr is None
    assert evidence(alert) == {
        "account_id": A,
        "account_name": "acct-10001",
        "freshness_status": "MISSING",
        "missing_snapshot": True,
        "snapshot_age_days": None,
        "anchor_snapshot_id": None,
        "snapshot_date": None,
    }


@pytest.mark.parametrize(
    ("snapshot_date", "severity", "age"),
    [
        # END_OF_DAY in Kolkata = 18:29:59.999999 UTC; AS_OF is 06:00 UTC on 15 Mar.
        (date(2026, 3, 8), None, 6),
        (date(2026, 3, 7), "WARNING", 7),
        (date(2026, 3, 1), "WARNING", 13),
        (date(2026, 2, 13), "WARNING", 29),
        (date(2026, 2, 12), "CRITICAL", 30),
        (date(2026, 2, 1), "CRITICAL", 41),
    ],
)
def test_stale_snapshot_severity_follows_adr_0005_freshness(
    snapshot_date: date, severity: str | None, age: int
) -> None:
    anchor = snapshot("5000.00", snapshot_date=snapshot_date)
    found = of(evaluate(snapshots=[anchor]), "STALE_SNAPSHOT")
    if severity is None:
        assert found == []
        return
    (alert,) = found
    assert alert.severity == severity
    assert alert.title == f"Balance for acct-10001 is {age} days old"
    assert alert.relevant_date == snapshot_date
    facts = evidence(alert)
    assert facts["snapshot_age_days"] == age
    assert facts["anchor_snapshot_id"] == anchor.id
    assert facts["missing_snapshot"] is False
    assert facts["freshness_status"] == severity


def test_stale_snapshot_explanation() -> None:
    alert = only(evaluate(snapshots=[snapshot("5000.00", snapshot_date=MARCH)]), "STALE_SNAPSHOT")
    assert alert.explanation == (
        "The latest balance snapshot for acct-10001 is dated 1 Mar 2026 and is 13 days old. "
        "Balances 7 or more days old are stale, and 30 or more days old are critical."
    )


# --- 7. OVERDUE_BILL and OVERDUE_INCOME -------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "severity"),
    [(1, None), (0, None), (-1, "WARNING"), (-30, "WARNING"), (-31, "CRITICAL"), (-90, "CRITICAL")],
)
def test_overdue_bill_severity(offset: int, severity: str | None) -> None:
    bill = expense("1500.00", day(offset))
    found = of(evaluate(snapshots=[snapshot("50000.00")], occurrences=[bill]), "OVERDUE_BILL")
    assert [a.severity for a in found] == ([severity] if severity else [])
    if found:
        assert evidence(found[0])["days_overdue"] == -offset


def test_overdue_bill_explanation_and_evidence() -> None:
    bill = expense("1500.00", day(-1))
    alert = only(evaluate(snapshots=[snapshot("50000.00")], occurrences=[bill]), "OVERDUE_BILL")
    assert alert.alert_key == f"OVERDUE_BILL:{bill.id}"
    assert alert.title == "Overdue bill: Rent"
    assert alert.explanation == (
        "Rent for ₹1,500.00 was expected on 14 Mar 2026 and is 1 day overdue. The projection "
        "counts it as due today until it is settled or skipped."
    )
    assert alert.relevant_date == day(-1)
    assert alert.amount_inr == D("1500.00")
    assert evidence(alert) == {
        "occurrence_id": bill.id,
        "account_id": A,
        "account_name": "acct-10001",
        "title": "Rent",
        "expected_date": day(-1),
        "expected_amount_inr": D("1500.00"),
        "days_overdue": 1,
    }


@pytest.mark.parametrize("status", ["SKIPPED", "SETTLED_WITH_TXN", "SETTLED_MANUAL_NO_TXN"])
def test_only_pending_occurrences_can_be_overdue(status: str) -> None:
    settled = day(-1) if status == "SETTLED_MANUAL_NO_TXN" else None
    bill = expense("1500.00", day(-5), status=status, settled_date=settled)
    report = evaluate(snapshots=[snapshot("50000.00")], occurrences=[bill])
    assert of(report, "OVERDUE_BILL") == []


def test_occurrences_on_archived_accounts_raise_nothing() -> None:
    report = evaluate(
        accounts=[account(A), account(B, archived=True)],
        snapshots=[snapshot("50000.00")],
        occurrences=[
            expense("1500.00", day(-5), account_id=B),
            income("10.00", day(-5), account_id=B),
        ],
    )
    assert report.alerts == ()


def test_overdue_income_is_info_and_says_it_is_not_projected() -> None:
    salary = income("25000.00", day(-2), "ESTIMATED")
    report = evaluate(snapshots=[snapshot("50000.00")], occurrences=[salary])
    alert = only(report, "OVERDUE_INCOME")
    assert alert.alert_key == f"OVERDUE_INCOME:{salary.id}"
    assert alert.severity == "INFO"
    assert alert.title == "Income not received: Salary"
    assert alert.explanation == (
        "Salary for ₹25,000.00 was expected on 13 Mar 2026 and is 2 days overdue. It is left out "
        "of the projection until it is posted or settled."
    )
    assert evidence(alert)["days_overdue"] == 2
    assert of(report, "OVERDUE_BILL") == []


def test_income_due_today_is_not_overdue() -> None:
    report = evaluate(snapshots=[snapshot("50000.00")], occurrences=[income("100.00", D0)])
    assert report.alerts == ()


# --- 8a. POTENTIAL_DOUBLE_COUNT: ambiguous same-day transaction -------------------------------


SNAP_TIME = datetime(2026, 3, 10, 9, 0, tzinfo=UTC)


def test_an_untimed_transaction_on_a_timestamped_snapshot_day_is_flagged() -> None:
    anchor = snapshot("5000.00", "AS_OF_TIMESTAMP", time_at=SNAP_TIME)
    groceries = txn("450.00", SNAP_DAY, title="Groceries")
    report = evaluate(snapshots=[anchor], transactions=[groceries])
    alert = only(report, "POTENTIAL_DOUBLE_COUNT")
    assert alert.alert_key == f"POTENTIAL_DOUBLE_COUNT:transaction:{groceries.id}"
    assert alert.severity == "WARNING"
    assert alert.title == "Untimed transaction on a snapshot day: Groceries"
    assert alert.explanation == (
        "Groceries for ₹450.00 on 10 Mar 2026 has no time and falls on the same day as the "
        "timestamped balance snapshot of acct-10001, so it is left out in case the snapshot "
        "already contains it. If the snapshot does not contain it, the projection is missing it."
    )
    assert alert.relevant_date == SNAP_DAY
    assert alert.amount_inr == D("450.00")
    assert evidence(alert) == {
        "reason": "AMBIGUOUS_SAME_DAY_TXN",
        "account_id": A,
        "account_name": "acct-10001",
        "transaction_id": groceries.id,
        "transaction_title": "Groceries",
        "snapshot_id": anchor.id,
        "txn_date": SNAP_DAY,
        "amount_inr": D("450.00"),
    }


@pytest.mark.parametrize("fix", ["decision", "time", "end_of_day"])
def test_a_decision_a_time_or_another_boundary_resolves_the_ambiguity(fix: str) -> None:
    mode = "END_OF_DAY" if fix == "end_of_day" else "AS_OF_TIMESTAMP"
    anchor = snapshot("5000.00", mode, time_at=None if mode == "END_OF_DAY" else SNAP_TIME)
    groceries = txn("450.00", SNAP_DAY)
    if fix == "time":
        groceries = replace(groceries, txn_time_at=SNAP_TIME + timedelta(hours=1))
    decisions = (
        [DecisionInput(anchor.id, groceries.id, "INCLUDED_IN_SNAPSHOT")]
        if fix == "decision"
        else []
    )
    report = evaluate(snapshots=[anchor], transactions=[groceries], decisions=decisions)
    assert of(report, "POTENTIAL_DOUBLE_COUNT") == []


# --- 8b. POTENTIAL_DOUBLE_COUNT: likely duplicate occurrence ----------------------------------


def duplicate_report(
    occurrence: OccurrenceInput,
    transactions: list[LedgerTransaction],
    *,
    category_id: uuid.UUID | None = None,
    matched: frozenset[uuid.UUID] = frozenset(),
    accounts: list[AccountInput] | None = None,
) -> AlertsReport:
    extra = AlertInputs(
        ledger_transactions=transactions,
        matched_transaction_ids=matched,
        occurrence_category_ids={occurrence.id: category_id},
    )
    return evaluate(
        extra=extra,
        accounts=accounts or [account(A), account(B)],
        snapshots=[snapshot("90000.00"), snapshot("90000.00", account_id=B)],
        occurrences=[occurrence],
    )


def facts_of(occurrence: OccurrenceInput, category_id: uuid.UUID | None) -> OccurrenceFacts:
    return OccurrenceFacts(
        occurrence_type=occurrence.occurrence_type,
        expected_date=occurrence.expected_date,
        expected_amount_inr=occurrence.expected_amount_inr,
        account_id=occurrence.account_id,
        category_id=category_id,
        title=occurrence.title,
    )


def score_of(
    occurrence: OccurrenceInput, txn_row: LedgerTransaction, category_id: uuid.UUID | None
) -> int:
    match = score_transaction(
        facts_of(occurrence, category_id),
        TransactionFacts(
            transaction_id=txn_row.id,
            txn_type=txn_row.txn_type,
            status=txn_row.status,
            transfer_id=txn_row.transfer_id,
            txn_date=txn_row.txn_date,
            amount_inr=txn_row.amount_inr,
            account_id=txn_row.account_id,
            category_id=txn_row.category_id,
            merchant_or_title=txn_row.title,
        ),
    )
    assert match is not None
    return match.score


def test_a_pending_bill_with_an_unlinked_matching_payment_is_flagged() -> None:
    # Amount exact 45 + 2 days 24 + same account 15 + (category 6 + title 4) = 94.
    bill = expense("1200.00", day(2), title="Electricity bill")
    paid = ledger("1200.00", D0, category_id=UTILITIES, title="Electricity")
    report = duplicate_report(bill, [paid], category_id=UTILITIES)
    alert = only(report, "POTENTIAL_DOUBLE_COUNT")
    assert alert.alert_key == f"POTENTIAL_DOUBLE_COUNT:occurrence:{bill.id}"
    assert alert.severity == "WARNING"
    assert alert.title == "Possible double count: Electricity bill"
    assert alert.explanation == (
        "Pending Electricity bill for ₹1,200.00 on 17 Mar 2026 matches Electricity for "
        "₹1,200.00 on 15 Mar 2026, a transaction no occurrence is linked to (match score 94 of "
        "100). If they are the same payment, the projection counts it twice."
    )
    assert alert.relevant_date == day(2)
    assert alert.amount_inr == D("1200.00")
    assert evidence(alert) == {
        "reason": "LIKELY_DUPLICATE_OCCURRENCE",
        "occurrence_id": bill.id,
        "transaction_id": paid.id,
        "account_id": A,
        "occurrence_title": "Electricity bill",
        "transaction_title": "Electricity",
        "match_score": 94,
        "expected_date": day(2),
        "txn_date": D0,
        "expected_amount_inr": D("1200.00"),
        "txn_amount_inr": D("1200.00"),
    }


@pytest.mark.parametrize(
    ("txn_title", "score", "flagged"),
    [
        # Within 2% 35 + 4 days 16 + same account 15 + title overlap 4/4 -> 4 = 70.
        ("Water bill March payment", 70, True),
        # Title overlap 3/4 -> 3: 69, one point short.
        ("Water bill March online", 69, False),
    ],
)
def test_the_duplicate_threshold_is_a_score_of_70(
    txn_title: str, score: int, flagged: bool
) -> None:
    bill = expense("1000.00", day(4), title="Water bill March payment")
    paid = ledger("1020.00", D0, title=txn_title)
    assert score_of(bill, paid, None) == score
    report = duplicate_report(bill, [paid])
    assert bool(of(report, "POTENTIAL_DOUBLE_COUNT")) is flagged


@pytest.mark.parametrize(("distance", "flagged"), [(31, True), (32, False)])
def test_only_transactions_within_31_days_are_scored(distance: int, flagged: bool) -> None:
    # Exact 45 + far 0 + account 15 + category 6 + title 4 = 70 at any distance.
    rent = expense("20000.00", D0, title="Rent")
    paid = ledger("20000.00", day(-distance), category_id=UTILITIES, title="Rent")
    assert score_of(rent, paid, UTILITIES) == 70
    report = duplicate_report(rent, [paid], category_id=UTILITIES)
    assert bool(of(report, "POTENTIAL_DOUBLE_COUNT")) is flagged


@pytest.mark.parametrize("change", ["linked", "voided", "transfer", "other_account", "income_txn"])
def test_ineligible_transactions_never_flag_a_duplicate(change: str) -> None:
    bill = expense("1200.00", day(2), title="Electricity bill")
    paid = ledger("1200.00", D0, category_id=UTILITIES, title="Electricity")
    matched: frozenset[uuid.UUID] = frozenset()
    if change == "linked":
        matched = frozenset({paid.id})
    elif change == "voided":
        paid = replace(paid, status="VOIDED")
    elif change == "transfer":
        paid = replace(paid, transfer_id=uid())
    elif change == "other_account":
        paid = replace(paid, account_id=B)
    else:
        paid = replace(paid, txn_type="INCOME")
    report = duplicate_report(bill, [paid], category_id=UTILITIES, matched=matched)
    assert of(report, "POTENTIAL_DOUBLE_COUNT") == []


def test_the_best_match_is_reported_once_per_occurrence() -> None:
    bill = expense("1200.00", day(2), title="Electricity bill")
    weaker = ledger("1200.00", day(-9), category_id=UTILITIES, title="Electricity")  # 45+8+15+10
    best = ledger("1200.00", D0, category_id=UTILITIES, title="Electricity")  # 45+24+15+10
    report = duplicate_report(bill, [weaker, best], category_id=UTILITIES)
    alert = only(report, "POTENTIAL_DOUBLE_COUNT")
    assert evidence(alert)["transaction_id"] == best.id
    assert evidence(alert)["match_score"] == 94


def test_a_pending_income_with_a_matching_receipt_is_flagged() -> None:
    # Exact 45 + 3 days 16 + account 15 + title 4 = 80.
    salary = income("50000.00", day(3))
    received = ledger("50000.00", D0, txn_type="INCOME", title="Salary")
    alert = only(duplicate_report(salary, [received]), "POTENTIAL_DOUBLE_COUNT")
    assert evidence(alert)["match_score"] == 80
    assert alert.explanation.endswith(
        "If they are the same income, the pending occurrence can count it again."
    )


def test_settled_occurrences_are_not_checked_for_duplicates() -> None:
    bill = expense("1200.00", day(-2), title="Electricity bill", status="SKIPPED")
    paid = ledger("1200.00", D0, title="Electricity bill")
    assert duplicate_report(bill, [paid]).alerts == ()


# --- 9. BUDGET_PACE -------------------------------------------------------------------------------


def budget_report(
    spent: str, *, on_day: int = 15, limit: str = "10000.00", month_start: date = MARCH
) -> AlertsReport:
    as_of = datetime(2026, 3, on_day, 6, 0, tzinfo=UTC)
    extra = AlertInputs(
        budgets=[budget(limit, month_start)],
        ledger_transactions=[ledger(spent, MARCH, category_id=GROCERIES)],
    )
    fresh = snapshot("90000.00", "START_OF_DAY", as_of.date())
    return evaluate(params(as_of=as_of), extra, snapshots=[fresh])


@pytest.mark.parametrize(
    ("on_day", "spent", "severity"),
    [
        (15, "10000.01", "CRITICAL"),  # over the limit
        (15, "10000.00", "CRITICAL"),  # exactly at the limit
        (15, "8000.00", "WARNING"),  # 80.00%
        (15, "7999.00", "WARNING"),  # 79.99%, but 7,999.00 x 31 > 10,000.00 x 15: ahead of pace
        (25, "7999.99", "WARNING"),  # 79.9999% rounds to 80.00%; not ahead (247,999.69 < 250,000)
        (25, "7999.49", None),  # 79.99%, not ahead (247,984.19 < 250,000)
        (20, "6000.00", None),  # 60.00% but behind pace: 186,000 < 200,000
        (15, "4900.00", None),  # ahead of pace (151,900 > 150,000) but below 50.00%
        (4, "5000.00", None),  # 50.00% and ahead, but before day 5
        (5, "5000.00", "WARNING"),  # day 5: 155,000 > 50,000
        (4, "8000.00", "WARNING"),  # the 80% rule needs no minimum day
        (15, "0.00", None),
    ],
)
def test_budget_pace_thresholds(on_day: int, spent: str, severity: str | None) -> None:
    found = of(budget_report(spent, on_day=on_day), "BUDGET_PACE")
    assert [a.severity for a in found] == ([severity] if severity else [])


def test_budget_exceeded_wording_and_evidence() -> None:
    alert = only(budget_report("10000.01"), "BUDGET_PACE")
    assert alert.title == "Groceries budget exceeded"
    assert alert.explanation == (
        "You have spent ₹10,000.01 of your ₹10,000.00 Groceries budget for March 2026 (100.00%) "
        "as of day 15 of 31. That is ₹0.01 over."
    )
    assert alert.action_hint == (
        "Review this month's Groceries transactions in the Transactions tab and the limit in the "
        "Budgets tab."
    )
    assert alert.relevant_date is None
    assert alert.amount_inr == D("10000.01")


def test_budget_fully_used_wording() -> None:
    alert = only(budget_report("10000.00"), "BUDGET_PACE")
    assert alert.title == "Groceries budget fully used"
    assert alert.explanation.endswith("Nothing is left for the rest of the month.")


def test_budget_ahead_of_pace_wording_and_evidence() -> None:
    # 5,000.00 x 31 / 15 = 10,333.333... -> 10,333.33.
    report = budget_report("5000.00")
    alert = only(report, "BUDGET_PACE")
    assert alert.alert_key.startswith("BUDGET_PACE:")
    assert alert.title == "Groceries spending ahead of pace"
    assert alert.explanation == (
        "You have spent ₹5,000.00 of your ₹10,000.00 Groceries budget for March 2026 (50.00%) "
        "as of day 15 of 31. At this pace the month would end at ₹10,333.33, above the limit."
    )
    facts = evidence(alert)
    assert facts == {
        "budget_id": facts["budget_id"],
        "category_id": GROCERIES,
        "category_name": "Groceries",
        "month": MARCH,
        "limit_inr": D("10000.00"),
        "spent_inr": D("5000.00"),
        "remaining_inr": D("5000.00"),
        "spent_pct": D("50.00"),
        "projected_month_end_inr": D("10333.33"),
        "day_of_month": 15,
        "days_in_month": 31,
    }
    kinds = {item.key: item.kind for item in alert.evidence}
    assert (kinds["month"], kinds["spent_pct"], kinds["day_of_month"]) == (
        "MONTH",
        "PERCENT",
        "INT",
    )


def test_budget_percentage_used_wording() -> None:
    alert = only(budget_report("7999.99", on_day=25), "BUDGET_PACE")
    assert alert.title == "Groceries budget 80.00% used"
    assert alert.explanation == (
        "You have spent ₹7,999.99 of your ₹10,000.00 Groceries budget for March 2026 (80.00%) "
        "as of day 25 of 31. ₹2,000.01 is left this month."
    )


def test_budgets_for_another_month_are_ignored() -> None:
    assert budget_report("20000.00", month_start=date(2026, 2, 1)).alerts == ()


def test_budget_spend_is_m5_rule_from_month_start_to_d0() -> None:
    rows = [
        ledger("1000.00", date(2026, 3, 2), category_id=GROCERIES),  # + 1,000.00
        ledger("500.00", date(2026, 3, 3), category_id=GROCERIES, status="PENDING"),  # + 500.00
        ledger("200.00", date(2026, 3, 4), category_id=GROCERIES, txn_type="REFUND"),  # - 200.00
        ledger("50.00", D0, category_id=GROCERIES),  # + 50.00 (on d0)
        ledger("300.00", date(2026, 3, 5), category_id=GROCERIES, status="VOIDED"),
        ledger("400.00", date(2026, 3, 6), category_id=UTILITIES),  # another category
        ledger("700.00", date(2026, 2, 28), category_id=GROCERIES),  # last month
        ledger("900.00", day(1), category_id=GROCERIES),  # after d0
        ledger("80.00", date(2026, 3, 7), category_id=GROCERIES, txn_type="INCOME"),
        ledger("60.00", date(2026, 3, 7), category_id=GROCERIES, txn_type="TRANSFER_OUT"),
    ]
    assert budget_spent(GROCERIES, rows, MARCH, D0) == D("1350.00")


def test_budget_rounding_is_half_up() -> None:
    # 0.01 x 100 / 8.00 = 0.125 -> 0.13 (half-even would give 0.12).
    assert budget_pace(budget("8.00"), D("0.01"), D0).spent_pct == D("0.13")
    # 0.03 x 31 / 2 = 0.465 -> 0.47 (half-even would give 0.46).
    assert budget_pace(budget("8.00"), D("0.03"), date(2026, 3, 2)).projected_month_end_inr == D(
        "0.47"
    )
    # February 2026 has 28 days.
    assert budget_pace(budget("8.00"), D("0.03"), date(2026, 2, 10)).days_in_month == 28


# --- Order, summary and filters ---------------------------------------------------------------


def mixed_inputs() -> tuple[ProjectionParams, AlertInputs, dict[str, Any]]:
    # A: 1,000.00 - Old bill 10.00 (rolled to d0) - Phone 20.00 (rolled) - Rent 1,500.00 on
    # 20 Mar = -530.00 -> SHORTFALL and ACCOUNT_SHORTFALL. B has no snapshot (STALE) and an
    # overdue salary (INFO). The Groceries budget is exceeded (CRITICAL).
    extra = AlertInputs(
        budgets=[budget("100.00")],
        ledger_transactions=[ledger("150.00", MARCH, account_id=B, category_id=GROCERIES)],
    )
    inputs = {
        "accounts": [account(A), account(B)],
        "snapshots": [snapshot("1000.00")],
        "occurrences": [
            expense("1500.00", day(5)),
            expense("10.00", day(-40), title="Old bill"),
            expense("20.00", day(-3), title="Phone"),
            income("25000.00", day(-1), account_id=B),
        ],
    }
    return params(), extra, inputs


def test_alerts_are_ordered_by_severity_then_category_rank() -> None:
    p, extra, inputs = mixed_inputs()
    report = evaluate(p, extra, **inputs)
    assert [(a.severity, a.category, a.title) for a in report.alerts] == [
        ("CRITICAL", "SHORTFALL", "Cash shortfall projected"),
        ("CRITICAL", "ACCOUNT_SHORTFALL", "acct-10001 projected below ₹0.00"),
        ("CRITICAL", "OVERDUE_BILL", "Overdue bill: Old bill"),
        ("CRITICAL", "BUDGET_PACE", "Groceries budget exceeded"),
        ("WARNING", "STALE_SNAPSHOT", "No balance recorded for acct-10002"),
        ("WARNING", "OVERDUE_BILL", "Overdue bill: Phone"),
        ("INFO", "OVERDUE_INCOME", "Income not received: Salary"),
    ]
    assert evidence(report.alerts[0])["min_liquid_balance_inr"] == D("-530.00")


def test_the_report_does_not_depend_on_input_order() -> None:
    p, extra, inputs = mixed_inputs()
    first = evaluate(p, extra, **inputs)
    shuffled = {key: list(reversed(value)) for key, value in inputs.items()}
    assert evaluate(p, extra, **shuffled) == first


def test_ties_break_on_date_then_larger_amount_then_key() -> None:
    bills = [
        expense("100.00", day(-3), title="X"),
        expense("200.00", day(-2), title="Z"),
        expense("300.00", day(-2), title="Y"),
        expense("200.00", day(-2), title="W"),
    ]
    report = evaluate(snapshots=[snapshot("90000.00")], occurrences=bills)
    titles = [a.title.removeprefix("Overdue bill: ") for a in of(report, "OVERDUE_BILL")]
    same = sorted((b for b in bills if b.title in ("Z", "W")), key=lambda b: f"OVERDUE_BILL:{b.id}")
    assert titles == ["X", "Y", *[b.title for b in same]]


def test_summary_counts_and_filters() -> None:
    p, extra, inputs = mixed_inputs()
    report = evaluate(p, extra, **inputs)
    summary = report.summary
    assert (summary.total_count, summary.critical_count) == (7, 4)
    assert (summary.warning_count, summary.info_count) == (2, 1)
    assert summary.by_category == {
        "SHORTFALL": 1,
        "BUFFER_BREACH": 0,
        "HORIZON_CLIFF": 0,
        "ACCOUNT_SHORTFALL": 1,
        "SAME_DAY_COLLISION": 0,
        "STALE_SNAPSHOT": 1,
        "OVERDUE_BILL": 2,
        "OVERDUE_INCOME": 1,
        "POTENTIAL_DOUBLE_COUNT": 0,
        "BUDGET_PACE": 1,
    }
    assert len(report.filtered(severity="CRITICAL")) == 4
    assert len(report.filtered(category="OVERDUE_BILL")) == 2
    assert [a.title for a in report.filtered(severity="WARNING", category="OVERDUE_BILL")] == [
        "Overdue bill: Phone"
    ]
    assert report.filtered(severity="INFO", category="SHORTFALL") == ()
    assert report.filtered() == report.alerts


def test_every_alert_is_well_formed() -> None:
    p, extra, inputs = mixed_inputs()
    report = evaluate(p, extra, **inputs)
    keys = [a.alert_key for a in report.alerts]
    assert len(keys) == len(set(keys))
    for alert in report.alerts:
        assert alert.alert_key.startswith(f"{alert.category}:")
        assert alert.amount_inr is None or alert.amount_inr >= 0
        evidence_keys = [item.key for item in alert.evidence]
        assert len(evidence_keys) == len(set(evidence_keys))
        for text in (alert.title, alert.explanation, alert.action_hint):
            assert text.strip() == text
            assert text
            assert not {"should", "recommend", "invest"} & set(text.casefold().split())
    assert report.alerts[0].evidence_value("shortfall_inr") == D("530.00")
    with pytest.raises(KeyError):
        report.alerts[0].evidence_value("no_such_key")


def test_evaluate_alerts_without_extra_inputs_skips_budget_and_duplicate_checks() -> None:
    cash = CashflowInputs(accounts=[account()], snapshots=[snapshot("100.00")])
    projection = project(cash, params())
    report = evaluate_alerts(projection, compute_sts(projection), cash)
    assert report.alerts == ()
