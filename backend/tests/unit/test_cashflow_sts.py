"""Pure cash-flow projection (L / U) and Safe-to-Spend: hand-verified Decimal cases (M7).

Every expected amount below is worked out by hand in the comment next to it.
The clock is pinned: ``AS_OF`` = 2026-03-15 06:00 UTC = 11:30 in Asia/Kolkata,
so ``d0`` = 2026-03-15.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import fields, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.domain.cashflow import (
    MAX_LOOKAHEAD_DAY,
    AccountInput,
    CashflowInputs,
    DecisionInput,
    EarmarkInput,
    IncomeCertaintyMode,
    OccurrenceInput,
    Projection,
    ProjectionParams,
    SnapshotInput,
    TransactionInput,
    local_d0,
    lookahead_end_day,
    manual_settlement_applies,
    project,
    resolve_boundary,
    signed_effect,
)
from app.domain.sts import MAX_BINDING_DRIVERS, compute_sts, summarize_warnings
from app.services.snapshots import normalize_boundary

TZ = "Asia/Kolkata"
AS_OF = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
D0 = date(2026, 3, 15)
SNAP_DAY = date(2026, 3, 10)
D = Decimal

_ids = iter(range(1, 1_000_000))


def uid() -> uuid.UUID:
    return uuid.UUID(int=next(_ids))


A = uuid.UUID(int=10_001)
B = uuid.UUID(int=10_002)
C = uuid.UUID(int=10_003)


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
    created_at: datetime | None = None,
    snapshot_id: uuid.UUID | None = None,
) -> SnapshotInput:
    boundary = normalize_boundary(
        snapshot_date=snapshot_date,
        boundary_mode=mode,  # type: ignore[arg-type]
        snapshot_time_at=time_at,
        snapshot_timezone=TZ,
    )
    return SnapshotInput(
        id=snapshot_id or uid(),
        account_id=account_id,
        balance_inr=D(balance),
        boundary_mode=mode,
        cutoff_rank=boundary.cutoff_rank,
        snapshot_date=snapshot_date,
        normalized_effective_at=boundary.normalized_effective_at,
        created_at=created_at or AS_OF - timedelta(days=1),
    )


def txn(
    amount: str,
    txn_date: date,
    *,
    direction: str = "DEBIT",
    status: str = "POSTED",
    account_id: uuid.UUID = A,
    time_at: datetime | None = None,
    transfer_id: uuid.UUID | None = None,
    title: str = "Shop",
) -> TransactionInput:
    return TransactionInput(
        id=uid(),
        account_id=account_id,
        direction=direction,
        amount_inr=D(amount),
        txn_date=txn_date,
        status=status,
        title=title,
        txn_time_at=time_at,
        transfer_id=transfer_id,
    )


def expense(
    amount: str,
    expected: date,
    *,
    status: str = "PENDING",
    account_id: uuid.UUID = A,
    title: str = "Bill",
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
    status: str = "PENDING",
    account_id: uuid.UUID = A,
    settled_date: date | None = None,
) -> OccurrenceInput:
    return OccurrenceInput(
        id=uid(),
        account_id=account_id,
        title="Salary",
        occurrence_type="INCOME",
        expected_date=expected,
        expected_amount_inr=D(amount),
        status=status,
        certainty=certainty,
        settled_date=settled_date,
        settled_amount_inr=D(amount) if settled_date else None,
    )


def earmark(
    amount: str, allocation_date: date, status: str = "PLANNED", *, archived: bool = False
) -> EarmarkInput:
    return EarmarkInput(
        id=uid(),
        goal_id=uid(),
        goal_name="Emergency fund",
        allocation_date=allocation_date,
        amount_inr=D(amount),
        status=status,
        goal_archived=archived,
    )


def run(p: ProjectionParams | None = None, **inputs: Any) -> Projection:
    inputs.setdefault("accounts", [account()])
    return project(CashflowInputs(**inputs), p or params())


def balance_of(projection: Projection, account_id: uuid.UUID = A) -> Decimal:
    return next(
        a.current_liquid_balance_inr for a in projection.accounts if a.account_id == account_id
    )


def point(projection: Projection, on: date) -> Any:
    return next(p for p in projection.points if p.date == on)


# --- d0, window and parameters ---------------------------------------------------------------


def test_d0_is_the_local_date_in_the_profile_timezone() -> None:
    assert local_d0(AS_OF, TZ) == D0
    # 20:00 UTC is already the next day in Kolkata (+05:30) but not in New York.
    late = datetime(2026, 3, 15, 20, 0, tzinfo=UTC)
    assert local_d0(late, TZ) == date(2026, 3, 16)
    assert local_d0(late, "America/New_York") == date(2026, 3, 15)


@pytest.mark.parametrize(
    ("horizon", "end"), [(1, 8), (7, 14), (30, 37), (90, 97), (364, 371), (365, 372)]
)
def test_lookahead_covers_seven_days_after_the_horizon_up_to_day_372(
    horizon: int, end: int
) -> None:
    assert lookahead_end_day(horizon) == end
    projection = run(params(horizon=horizon))
    assert len(projection.points) == end + 1
    assert projection.points[0].date == D0
    assert projection.points[-1].date == day(end)
    assert len(projection.horizon_points) == horizon + 1
    assert len(projection.lookahead_points) == 7
    assert projection.lookahead_points[0].date == day(horizon + 1)
    assert lookahead_end_day(365) == MAX_LOOKAHEAD_DAY


@pytest.mark.parametrize(
    "changes",
    [
        {"horizon_days": 0},
        {"horizon_days": 366},
        {"income_certainty": "EVERYTHING"},
        {"safety_buffer_inr": D("-0.01")},
        {"safety_buffer_inr": D("NaN")},
        {"as_of": datetime(2026, 3, 15, 6, 0)},  # noqa: DTZ001 - naive on purpose
        {"profile_timezone": "Mars/Olympus_Mons"},
    ],
)
def test_invalid_parameters_are_refused(changes: dict[str, Any]) -> None:
    values: dict[str, Any] = {
        "as_of": AS_OF,
        "profile_timezone": TZ,
        "horizon_days": 30,
        "income_certainty": "CONFIRMED_ONLY",
        "safety_buffer_inr": D("0.00"),
    }
    values.update(changes)
    with pytest.raises(ValueError):  # noqa: PT011 - each case has its own message
        ProjectionParams(**values)


# --- anchor and snapshot boundaries (ADR-0001) -----------------------------------------------


def _boundary_txns() -> tuple[TransactionInput, ...]:
    return (
        txn("100.00", date(2026, 3, 9)),  # before the snapshot day
        txn("50.00", SNAP_DAY),  # same day, no time
        txn("30.00", date(2026, 3, 11)),  # after the snapshot day
    )


def test_start_of_day_snapshot_applies_same_day_transactions() -> None:
    projection = run(snapshots=[snapshot("1000.00", "START_OF_DAY")], transactions=_boundary_txns())
    # 1000 - 50 (same day) - 30 (after); the 9 March debit is before the snapshot.
    assert balance_of(projection) == D("920.00")


def test_end_of_day_snapshot_already_contains_same_day_transactions() -> None:
    projection = run(snapshots=[snapshot("1000.00", "END_OF_DAY")], transactions=_boundary_txns())
    assert balance_of(projection) == D("970.00")  # 1000 - 30


def test_as_of_timestamp_snapshot_splits_the_day_and_flags_untimed_transactions() -> None:
    noon = datetime(2026, 3, 10, 6, 30, tzinfo=UTC)  # 12:00 IST
    earlier = txn("40.00", SNAP_DAY, time_at=datetime(2026, 3, 10, 4, 30, tzinfo=UTC))
    later = txn("20.00", SNAP_DAY, time_at=datetime(2026, 3, 10, 7, 30, tzinfo=UTC))
    exactly = txn("7.00", SNAP_DAY, time_at=noon)  # <= the boundary: already included
    untimed = txn("50.00", SNAP_DAY)
    after = txn("30.00", date(2026, 3, 11))
    projection = run(
        snapshots=[snapshot("1000.00", "AS_OF_TIMESTAMP", time_at=noon)],
        transactions=[earlier, later, exactly, untimed, after],
    )
    # 1000 - 20 (13:00 IST, after the boundary) - 30 (next day); 40 and 7 are covered;
    # the untimed 50 is left out and reported.
    assert balance_of(projection) == D("950.00")
    assert projection.accounts[0].ambiguous_same_day_txn_ids == (untimed.id,)
    assert summarize_warnings(projection).ambiguous_same_day_txn_count == 1


def test_explicit_decisions_override_the_date_rule() -> None:
    anchor = snapshot("1000.00", "END_OF_DAY")
    before, same, after = _boundary_txns()
    decisions = [
        DecisionInput(anchor.id, before.id, "EXCLUDED_FROM_SNAPSHOT"),  # now applied
        DecisionInput(anchor.id, after.id, "INCLUDED_IN_SNAPSHOT"),  # now skipped
        DecisionInput(anchor.id, same.id, "EXCLUDED_FROM_SNAPSHOT"),  # END_OF_DAY would skip
    ]
    projection = run(snapshots=[anchor], transactions=[before, same, after], decisions=decisions)
    assert balance_of(projection) == D("850.00")  # 1000 - 100 - 50


def test_a_decision_settles_an_ambiguous_same_day_transaction() -> None:
    noon = datetime(2026, 3, 10, 6, 30, tzinfo=UTC)
    anchor = snapshot("1000.00", "AS_OF_TIMESTAMP", time_at=noon)
    untimed = txn("50.00", SNAP_DAY)
    for decision, expected in (
        ("EXCLUDED_FROM_SNAPSHOT", "950.00"),
        ("INCLUDED_IN_SNAPSHOT", "1000.00"),
    ):
        projection = run(
            snapshots=[anchor],
            transactions=[untimed],
            decisions=[DecisionInput(anchor.id, untimed.id, decision)],
        )
        assert balance_of(projection) == D(expected)
        assert projection.accounts[0].ambiguous_same_day_txn_ids == ()


def test_decisions_recorded_against_an_older_snapshot_are_ignored() -> None:
    old = snapshot("500.00", "END_OF_DAY", date(2026, 3, 1))
    anchor = snapshot("1000.00", "END_OF_DAY")
    before = txn("100.00", date(2026, 3, 9))
    projection = run(
        snapshots=[old, anchor],
        transactions=[before],
        decisions=[DecisionInput(old.id, before.id, "EXCLUDED_FROM_SNAPSHOT")],
    )
    assert projection.accounts[0].anchor_snapshot_id == anchor.id
    assert balance_of(projection) == D("1000.00")


def test_anchor_is_the_latest_snapshot_effective_at_or_before_as_of() -> None:
    older = snapshot("100.00", "END_OF_DAY", date(2026, 3, 1))
    same_instant_sod = snapshot("200.00", "START_OF_DAY", date(2026, 3, 12))
    later_created = snapshot(
        "300.00", "START_OF_DAY", date(2026, 3, 12), created_at=AS_OF - timedelta(hours=1)
    )
    future = snapshot("999.00", "START_OF_DAY", date(2026, 3, 16))  # effective after as_of
    projection = run(snapshots=[future, older, same_instant_sod, later_created])
    # Same effective instant and rank: the later created_at wins.
    assert projection.accounts[0].anchor_snapshot_id == later_created.id
    assert balance_of(projection) == D("300.00")


def test_without_a_snapshot_every_transaction_replays_from_zero() -> None:
    projection = run(
        transactions=[
            txn("5000.00", date(2025, 1, 1), direction="CREDIT"),
            txn("1200.00", date(2026, 3, 1)),
            txn("300.00", D0),  # today counts in the current balance
        ]
    )
    summary = projection.accounts[0]
    assert summary.missing_snapshot is True
    assert (summary.freshness_status, summary.snapshot_age_days) == ("MISSING", None)
    assert summary.current_liquid_balance_inr == D("3500.00")  # 5000 - 1200 - 300
    assert summarize_warnings(projection).missing_snapshot_count == 1


def test_resolve_boundary_table() -> None:
    sod = snapshot("0.00", "START_OF_DAY")
    eod = snapshot("0.00", "END_OF_DAY")
    same = txn("1.00", SNAP_DAY)
    assert resolve_boundary(same, None, None) == "APPLY"
    assert resolve_boundary(same, sod, None) == "APPLY"
    assert resolve_boundary(same, eod, None) == "COVERED"
    assert resolve_boundary(same, eod, "EXCLUDED_FROM_SNAPSHOT") == "APPLY"
    assert resolve_boundary(same, sod, "INCLUDED_IN_SNAPSHOT") == "COVERED"
    assert resolve_boundary(txn("1.00", date(2026, 3, 9)), sod, None) == "COVERED"
    assert resolve_boundary(txn("1.00", date(2026, 3, 11)), eod, None) == "APPLY"


# --- pending asymmetry (ADR-0004) ------------------------------------------------------------


def test_pending_debits_count_at_once_and_pending_credits_wait() -> None:
    posted_credit = txn("500.00", date(2026, 3, 1), direction="CREDIT")
    pending_debit = txn("200.00", date(2026, 3, 2), status="PENDING")
    pending_credit = txn("300.00", date(2026, 3, 3), direction="CREDIT", status="PENDING")
    voided = txn("1000.00", date(2026, 3, 4), status="VOIDED")
    projection = run(transactions=[posted_credit, pending_debit, pending_credit, voided])
    assert balance_of(projection) == D("300.00")  # 500 - 200
    assert signed_effect(pending_debit) == D("-200.00")
    assert signed_effect(pending_credit) == D("0.00")
    assert signed_effect(voided) == D("0.00")


def test_future_dated_transactions_land_on_their_date_with_the_same_asymmetry() -> None:
    projection = run(
        snapshots=[snapshot("1000.00", "START_OF_DAY", D0)],
        transactions=[
            txn("40.00", day(5), status="PENDING"),
            txn("60.00", day(5), direction="CREDIT", status="PENDING"),
            txn("70.00", day(5), direction="CREDIT"),
        ],
    )
    assert balance_of(projection) == D("1000.00")
    p5 = point(projection, day(5))
    assert (p5.outflows_inr, p5.inflows_inr) == (D("40.00"), D("70.00"))
    assert (p5.trough_liquid_inr, p5.closing_liquid_inr) == (D("960.00"), D("1030.00"))
    assert [i.kind for i in projection.outflow_items] == ["FUTURE_TRANSACTION"]


# --- manual settlements (ADR-0009) -----------------------------------------------------------


def test_manual_settlement_counts_until_a_snapshot_covers_it() -> None:
    anchor = snapshot("1000.00", "END_OF_DAY")  # 10 March
    after = expense(
        "250.00", date(2026, 3, 12), status="SETTLED_MANUAL_NO_TXN", settled_date=date(2026, 3, 12)
    )
    same_day = expense("70.00", SNAP_DAY, status="SETTLED_MANUAL_NO_TXN", settled_date=SNAP_DAY)
    before = expense(
        "90.00", date(2026, 3, 8), status="SETTLED_MANUAL_NO_TXN", settled_date=date(2026, 3, 8)
    )
    got_paid = income(
        "400.00", date(2026, 3, 13), status="SETTLED_MANUAL_NO_TXN", settled_date=date(2026, 3, 13)
    )
    projection = run(snapshots=[anchor], occurrences=[after, same_day, before, got_paid])
    # 1000 - 250 + 400; the 10 March (END_OF_DAY) and 8 March settlements are inside the snapshot.
    assert balance_of(projection) == D("1150.00")
    # Each counts once, on d0's balance: nothing is projected later.
    assert projection.points[0].outflows_inr == D("0.00")


def test_manual_settlement_on_a_start_of_day_snapshot_date_still_counts() -> None:
    anchor = snapshot("1000.00", "START_OF_DAY")
    same_day = expense("70.00", SNAP_DAY, status="SETTLED_MANUAL_NO_TXN", settled_date=SNAP_DAY)
    assert balance_of(run(snapshots=[anchor], occurrences=[same_day])) == D("930.00")
    assert manual_settlement_applies(SNAP_DAY, anchor) is True
    assert (
        manual_settlement_applies(
            SNAP_DAY,
            snapshot("0.00", "AS_OF_TIMESTAMP", time_at=datetime(2026, 3, 10, 6, 30, tzinfo=UTC)),
        )
        is False
    )
    assert manual_settlement_applies(date(2000, 1, 1), None) is True


def test_manual_settlement_after_a_newer_snapshot_is_dropped() -> None:
    settled = expense(
        "250.00", date(2026, 3, 12), status="SETTLED_MANUAL_NO_TXN", settled_date=date(2026, 3, 12)
    )
    before = run(snapshots=[snapshot("1000.00", "END_OF_DAY")], occurrences=[settled])
    newer = snapshot("750.00", "END_OF_DAY", date(2026, 3, 13))  # the bank now shows it
    after = run(snapshots=[snapshot("1000.00", "END_OF_DAY"), newer], occurrences=[settled])
    assert balance_of(before) == D("750.00")
    assert balance_of(after) == D("750.00")  # not 500: no double count


# --- scheduled occurrences, overdue and certainty (ADR-0004, ADR-0005) -----------------------


def test_overdue_expenses_roll_onto_d0_forever_and_overdue_income_is_not_added() -> None:
    occurrences = [
        expense("100.00", date(2026, 3, 1)),  # 14 days late
        expense("200.00", date(2026, 2, 13)),  # exactly 30 days late: overdue, not severe
        expense("300.00", date(2026, 2, 12)),  # 31 days late: severe
        expense("400.00", date(2020, 1, 1)),  # years late: still counted
        expense("999.00", date(2026, 3, 1), status="SKIPPED"),
        expense("888.00", date(2026, 3, 1), status="SETTLED_WITH_TXN"),
        income("5000.00", date(2026, 3, 10)),  # missed salary: never added
        income("700.00", date(2026, 3, 11), "ESTIMATED"),
    ]
    projection = run(snapshots=[snapshot("10000.00", "START_OF_DAY", D0)], occurrences=occurrences)
    first = projection.points[0]
    assert first.outflows_inr == D("1000.00")  # 100 + 200 + 300 + 400
    assert first.inflows_inr == D("0.00")
    assert first.trough_liquid_inr == D("9000.00")
    warnings = summarize_warnings(projection)
    assert (warnings.overdue_expense_count, warnings.severely_overdue_expense_count) == (4, 2)
    assert warnings.overdue_income_count == 2
    assert all(i.is_overdue and i.date == D0 for i in projection.outflow_items)


def test_due_today_is_projected_on_d0_but_not_overdue() -> None:
    projection = run(occurrences=[expense("100.00", D0)])
    assert projection.points[0].outflows_inr == D("100.00")
    assert summarize_warnings(projection).overdue_expense_count == 0


def test_income_certainty_flip_changes_safe_to_spend() -> None:
    inputs: dict[str, Any] = {
        "snapshots": [snapshot("1000.00", "START_OF_DAY", D0)],
        "occurrences": [
            income("2000.00", day(3), "ESTIMATED"),
            expense("1500.00", day(5)),
            income("100.00", day(10), "CONFIRMED"),
        ],
    }
    confirmed = run(params(certainty="CONFIRMED_ONLY"), **inputs)
    estimated = run(params(certainty="INCLUDE_ESTIMATED"), **inputs)
    # Confirmed only: 1000 - 1500 = -500 on day 5.
    assert compute_sts(confirmed).min_unencumbered_balance_inr == D("-500.00")
    assert compute_sts(confirmed).safe_to_spend_inr == D("0.00")
    assert confirmed.includes_estimated_income is False
    # Estimated income: 1000 -> 3000 (day 3) -> 1500 (day 5) -> 1600; the minimum is today.
    assert compute_sts(estimated).min_unencumbered_balance_inr == D("1000.00")
    assert compute_sts(estimated).safe_to_spend_inr == D("1000.00")
    assert estimated.includes_estimated_income is True


# --- same-day ordering (ADR-0002) ------------------------------------------------------------


def test_outflows_come_before_inflows_and_a_masked_dip_is_a_collision() -> None:
    projection = run(
        params(buffer="500.00"),
        snapshots=[snapshot("1000.00", "START_OF_DAY", D0)],
        occurrences=[expense("800.00", day(2), title="Rent"), income("2000.00", day(2))],
    )
    p2 = point(projection, day(2))
    assert p2.opening_liquid_inr == D("1000.00")
    assert p2.trough_liquid_inr == D("200.00")  # 1000 - 800
    assert p2.closing_liquid_inr == D("2200.00")  # 200 + 2000
    assert p2.same_day_collision is True  # trough 200 < 500 <= close 2200
    assert point(projection, day(3)).opening_liquid_inr == D("2200.00")
    sts = compute_sts(projection)
    assert sts.min_unencumbered_balance_inr == D("200.00")
    assert sts.binding_trough_date == day(2)
    assert sts.safe_to_spend_inr == D("0.00")  # max(0, 200 - 500)
    assert summarize_warnings(projection).same_day_collision_count == 1


def test_no_collision_when_the_trough_stays_above_the_buffer() -> None:
    projection = run(
        params(buffer="100.00"),
        snapshots=[snapshot("1000.00", "START_OF_DAY", D0)],
        occurrences=[expense("800.00", day(2)), income("2000.00", day(2))],
    )
    assert point(projection, day(2)).same_day_collision is False  # trough 200 >= 100
    assert compute_sts(projection).safe_to_spend_inr == D("100.00")  # 200 - 100


# --- dual curves L / U (ADR-0006) ------------------------------------------------------------


def test_earmarks_lower_unencumbered_cash_and_sts_but_never_liquid_cash() -> None:
    planned = earmark("3000.00", day(5))
    completed = earmark("1000.00", date(2026, 3, 1), "COMPLETED")
    projection = run(
        snapshots=[snapshot("10000.00", "START_OF_DAY", D0)],
        earmarks=[
            planned,
            completed,
            earmark("5000.00", day(1), "SKIPPED"),  # ignored
            earmark("2000.00", day(1), archived=True),  # archived goal: ignored
            earmark("9000.00", day(40)),  # after the window (day 37): ignored
        ],
    )
    assert all(p.trough_liquid_inr == D("10000.00") for p in projection.points)
    assert projection.points[0].earmarked_cumulative_inr == D("1000.00")
    assert projection.points[0].trough_unencumbered_inr == D("9000.00")
    assert point(projection, day(5)).trough_unencumbered_inr == D("6000.00")  # 10000 - 4000
    sts = compute_sts(projection)
    assert sts.min_liquid_balance_inr == D("10000.00")
    assert sts.min_unencumbered_balance_inr == D("6000.00")
    assert sts.binding_trough_date == day(5)
    assert sts.safe_to_spend_inr == D("6000.00")
    assert [d.source_id for d in sts.binding_drivers] == [planned.id, completed.id]
    assert projection.earmarked_at_d0_inr == D("1000.00")


# --- horizon cliff (ADR-0003) ----------------------------------------------------------------


def test_rent_two_days_past_a_30_day_horizon_triggers_the_cliff() -> None:
    rent = expense("30000.00", day(32), title="Rent")
    projection = run(
        params(horizon=30, buffer="5000.00"),
        snapshots=[snapshot("50000.00", "START_OF_DAY", D0)],
        occurrences=[rent],
    )
    sts = compute_sts(projection)
    assert sts.min_unencumbered_balance_inr == D("50000.00")
    assert sts.safe_to_spend_inr == D("45000.00")  # 50000 - 5000
    assert sts.binding_drivers == ()  # nothing inside the horizon
    cliff = sts.horizon_cliff
    assert cliff.triggered is True
    assert (cliff.lookahead_days, cliff.lookahead_start_date, cliff.lookahead_end_date) == (
        7,
        day(31),
        day(37),
    )
    assert cliff.lookahead_min_unencumbered_inr == D("20000.00")  # 50000 - 30000
    assert cliff.cliff_date == day(32)
    assert cliff.projected_unencumbered_after_sts_inr == D("-25000.00")  # 20000 - 45000
    assert cliff.cliff_safe_sts_inr == D("15000.00")  # min(50000, 20000) - 5000


def test_a_bill_on_day_370_of_a_365_day_horizon_triggers_the_cliff() -> None:
    bill = expense("40000.00", day(370))
    projection = run(
        params(horizon=365, buffer="1000.00"),
        snapshots=[snapshot("50000.00", "START_OF_DAY", D0)],
        occurrences=[bill],
    )
    assert projection.points[-1].date == day(372) == date(2027, 3, 22)
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("49000.00")
    cliff = sts.horizon_cliff
    assert cliff.triggered is True
    assert cliff.cliff_date == day(370) == date(2027, 3, 20)
    assert cliff.lookahead_min_unencumbered_inr == D("10000.00")
    assert cliff.projected_unencumbered_after_sts_inr == D("-39000.00")  # 10000 - 49000
    assert cliff.cliff_safe_sts_inr == D("9000.00")  # 10000 - 1000


def test_a_bill_after_day_372_is_outside_the_lookahead() -> None:
    projection = run(
        params(horizon=365, buffer="1000.00"),
        snapshots=[snapshot("50000.00", "START_OF_DAY", D0)],
        occurrences=[expense("40000.00", day(373))],
    )
    sts = compute_sts(projection)
    assert sts.horizon_cliff.triggered is False
    assert sts.horizon_cliff.cliff_date is None
    assert sts.horizon_cliff.cliff_safe_sts_inr == sts.safe_to_spend_inr == D("49000.00")


def test_no_cliff_when_the_lookahead_is_not_lower_than_the_horizon_trough() -> None:
    projection = run(
        params(horizon=30, buffer="5000.00"),
        snapshots=[snapshot("50000.00", "START_OF_DAY", D0)],
        occurrences=[expense("30000.00", day(10))],
    )
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("15000.00")  # 20000 - 5000
    cliff = sts.horizon_cliff
    assert cliff.lookahead_min_unencumbered_inr == D("20000.00")  # equal, not lower
    assert cliff.projected_unencumbered_after_sts_inr == D("5000.00")  # exactly the buffer
    assert cliff.triggered is False
    assert cliff.cliff_safe_sts_inr == sts.safe_to_spend_inr


def test_rule_choice_a_breached_horizon_with_a_no_deeper_lookahead_does_not_trigger() -> None:
    # The literal "projected_u_after_sts < buffer" alone would fire here (1000 - 0 < 5000), but
    # the breach is already the horizon's (STS = 0) and nothing new lies past it.
    projection = run(
        params(horizon=30, buffer="5000.00"), snapshots=[snapshot("1000.00", "START_OF_DAY", D0)]
    )
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("0.00")
    cliff = sts.horizon_cliff
    assert cliff.projected_unencumbered_after_sts_inr == D("1000.00")
    assert cliff.projected_unencumbered_after_sts_inr < sts.safety_buffer_inr
    assert cliff.triggered is False


def test_rule_choice_a_breached_horizon_with_a_deeper_lookahead_triggers() -> None:
    projection = run(
        params(horizon=30, buffer="5000.00"),
        snapshots=[snapshot("1000.00", "START_OF_DAY", D0)],
        occurrences=[expense("500.00", day(33))],
    )
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("0.00")
    cliff = sts.horizon_cliff
    assert cliff.triggered is True
    assert cliff.cliff_date == day(33)
    assert cliff.projected_unencumbered_after_sts_inr == D("500.00")
    assert cliff.cliff_safe_sts_inr == D("0.00")


def test_earmarks_just_past_the_horizon_also_trigger_the_cliff() -> None:
    projection = run(
        params(horizon=7),
        snapshots=[snapshot("10000.00", "START_OF_DAY", D0)],
        earmarks=[earmark("4000.00", day(9))],
    )
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("10000.00")
    assert sts.horizon_cliff.triggered is True
    assert sts.horizon_cliff.cliff_safe_sts_inr == D("6000.00")


# --- accounts, transfers and archived accounts -----------------------------------------------


def test_account_shortfall_is_visible_even_when_the_aggregate_is_positive() -> None:
    projection = run(
        accounts=[account(A), account(B)],
        snapshots=[
            snapshot("10000.00", "START_OF_DAY", D0, account_id=A),
            snapshot("100.00", "START_OF_DAY", D0, account_id=B),
        ],
        occurrences=[expense("500.00", day(5), account_id=B)],
    )
    sts = compute_sts(projection)
    assert sts.min_liquid_balance_inr == D("9600.00")  # 10100 - 500
    a, b = projection.accounts
    assert (a.min_projected_liquid_balance_inr, a.min_balance_date) == (D("10000.00"), D0)
    assert (b.min_projected_liquid_balance_inr, b.min_balance_date) == (D("-400.00"), day(5))
    assert (a.has_account_shortfall, b.has_account_shortfall) == (False, True)
    assert summarize_warnings(projection).account_shortfall_count == 1


def test_account_minimum_only_looks_at_the_horizon() -> None:
    projection = run(
        params(horizon=7),
        snapshots=[snapshot("100.00", "START_OF_DAY", D0)],
        occurrences=[expense("500.00", day(9))],
    )
    assert projection.accounts[0].has_account_shortfall is False


def test_transfers_between_own_accounts_are_neutral_in_the_aggregate() -> None:
    header, to_archived = uid(), uid()
    projection = run(
        accounts=[account(A), account(B), account(C, archived=True)],
        snapshots=[
            snapshot("10000.00", "START_OF_DAY", D0, account_id=A),
            snapshot("0.00", "START_OF_DAY", D0, account_id=B),
        ],
        transactions=[
            # Past transfer A -> B: replayed into both balances.
            txn("1000.00", date(2026, 3, 15), transfer_id=header, account_id=A),
            txn("1000.00", date(2026, 3, 15), direction="CREDIT", transfer_id=header, account_id=B),
            # Future transfer A -> B on day 3.
            txn("2000.00", day(3), transfer_id=uid(), account_id=A),
            txn("2000.00", day(3), direction="CREDIT", transfer_id=uid(), account_id=B),
            # Future transfer A -> archived C on day 4: leaves the active accounts.
            txn("500.00", day(4), transfer_id=to_archived, account_id=A),
            txn("500.00", day(4), direction="CREDIT", transfer_id=to_archived, account_id=C),
        ],
    )
    assert (balance_of(projection, A), balance_of(projection, B)) == (D("9000.00"), D("1000.00"))
    assert projection.current_liquid_balance_inr == D("10000.00")
    p3, p4 = point(projection, day(3)), point(projection, day(4))
    assert (p3.outflows_inr, p3.inflows_inr) == (D("0.00"), D("0.00"))
    assert (p4.outflows_inr, p4.trough_liquid_inr) == (D("500.00"), D("9500.00"))
    a = projection.accounts[0]
    assert (a.min_projected_liquid_balance_inr, a.min_balance_date) == (D("6500.00"), day(4))
    assert projection.outflow_items == ()  # transfers are never binding drivers
    assert [x.account_id for x in projection.accounts] == [A, B]


def test_archived_accounts_are_left_out_entirely() -> None:
    projection = run(
        accounts=[account(A), account(B, archived=True)],
        snapshots=[snapshot("100.00", "START_OF_DAY", D0, account_id=B)],
        transactions=[txn("50.00", date(2026, 3, 1), account_id=B)],
        occurrences=[expense("70.00", date(2026, 1, 1), account_id=B)],
    )
    assert [a.account_id for a in projection.accounts] == [A]
    assert projection.current_liquid_balance_inr == D("0.00")
    assert summarize_warnings(projection).overdue_expense_count == 0


def test_freshness_follows_the_anchor_age() -> None:
    projection = run(
        accounts=[account(A), account(B), account(C)],
        snapshots=[
            snapshot("1.00", "START_OF_DAY", date(2026, 3, 12), account_id=A),
            snapshot("1.00", "START_OF_DAY", date(2026, 3, 1), account_id=B),
            snapshot("1.00", "START_OF_DAY", date(2026, 1, 1), account_id=C),
        ],
    )
    assert [a.freshness_status for a in projection.accounts] == ["FRESH", "WARNING", "CRITICAL"]
    warnings = summarize_warnings(projection)
    assert (warnings.stale_warning_count, warnings.stale_critical_count) == (1, 1)


# --- STS drivers and determinism -------------------------------------------------------------


def test_binding_drivers_are_the_largest_items_up_to_the_binding_date() -> None:
    amounts = ["100.00", "600.00", "300.00", "500.00", "200.00", "400.00"]
    occurrences = [expense(a, day(i + 1), title=f"bill-{a}") for i, a in enumerate(amounts)]
    later = expense("9000.00", day(20))
    income_after = income("50000.00", day(21))
    projection = run(
        snapshots=[snapshot("20000.00", "START_OF_DAY", D0)],
        occurrences=[*occurrences, later, income_after],
    )
    sts = compute_sts(projection)
    # 20000 - 2100 (days 1-6) - 9000 (day 20) = 8900 on day 20, then +50000.
    assert sts.min_unencumbered_balance_inr == D("8900.00")
    assert sts.binding_trough_date == day(20)
    assert len(sts.binding_drivers) == MAX_BINDING_DRIVERS
    assert [d.amount_inr for d in sts.binding_drivers] == [
        D("9000.00"),
        D("600.00"),
        D("500.00"),
        D("400.00"),
        D("300.00"),
    ]


def test_projection_is_independent_of_input_order() -> None:
    txns = [txn(f"{n}.00", day(-n)) for n in range(1, 8)]
    occs = [expense(f"{n}0.00", day(n)) for n in range(1, 8)]
    marks = [earmark(f"{n}.50", day(n)) for n in range(1, 8)]
    baseline = run(transactions=txns, occurrences=occs, earmarks=marks)
    shuffler = random.Random(7)  # noqa: S311 - deterministic shuffle, not crypto
    for _ in range(5):
        shuffler.shuffle(txns)
        shuffler.shuffle(occs)
        shuffler.shuffle(marks)
        assert run(transactions=txns, occurrences=occs, earmarks=marks) == baseline


def test_every_amount_is_a_decimal_never_a_float() -> None:
    projection = run(
        snapshots=[snapshot("1234.56", "START_OF_DAY", D0)],
        occurrences=[expense("0.01", day(1)), income("99.99", day(2))],
        earmarks=[earmark("0.10", day(1))],
    )
    for curve_point in projection.points:
        for field in fields(curve_point):
            value = getattr(curve_point, field.name)
            assert not isinstance(value, float)
            if field.name.endswith("_inr"):
                assert isinstance(value, Decimal)
    sts = compute_sts(projection)
    assert sts.safe_to_spend_inr == D("1234.45")  # 1234.56 - 0.01 - 0.10 on day 1
    assert isinstance(sts.safe_to_spend_inr, Decimal)


def test_sts_never_goes_below_zero_and_buffer_is_subtracted_exactly() -> None:
    base = run(params(buffer="999.99"), snapshots=[snapshot("1000.00", "START_OF_DAY", D0)])
    assert compute_sts(base).safe_to_spend_inr == D("0.01")
    deeper = replace(base.params, safety_buffer_inr=D("1000.01"))
    assert compute_sts(
        run(deeper, snapshots=[snapshot("1000.00", "START_OF_DAY", D0)])
    ).safe_to_spend_inr == D("0.00")
