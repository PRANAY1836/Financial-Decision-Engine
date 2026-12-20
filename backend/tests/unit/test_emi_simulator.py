"""EMI schedules and the Purchase Impact Simulator: exact Decimal cases (Milestone 8).

The three frozen reference vectors (ADR-0010) must match to the paisa. The
clock is pinned like Milestone 7: ``AS_OF`` = 2026-03-15 06:00 UTC = 11:30 in
Asia/Kolkata, so ``d0`` = 2026-03-15. Every expected curve value is worked
out by hand in the comment next to it.
"""

from __future__ import annotations

import copy
import itertools
import random
import uuid
from dataclasses import fields
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

import pytest

from app.domain.cashflow import (
    AccountInput,
    CashflowInputs,
    EarmarkInput,
    OccurrenceInput,
    Projection,
    ProjectionParams,
    SnapshotInput,
    project,
)
from app.domain.emi import EMI_MODES, EmiMode, EmiSchedule, EmiTerms, build_schedule
from app.domain.simulator import (
    Purchase,
    TargetDateOutOfRangeError,
    overlay_outflows,
    simulate,
)
from app.services.snapshots import normalize_boundary

TZ = "Asia/Kolkata"
AS_OF = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
D0 = date(2026, 3, 15)
D = Decimal
CENT = D("0.01")
ACCOUNT = uuid.UUID(int=20_001)

_ids = iter(range(1, 1_000_000))


def uid() -> uuid.UUID:
    return uuid.UUID(int=next(_ids))


def day(offset: int) -> date:
    return D0 + timedelta(days=offset)


def amounts(schedule: EmiSchedule, field: str) -> list[str]:
    return [str(getattr(item, field)) for item in schedule.installments]


def sixty_thousand(mode: EmiMode, rate: str, **extra: Any) -> EmiSchedule:
    terms = EmiTerms(mode=mode, tenure_months=6, annual_interest_rate_pct=D(rate), **extra)
    return build_schedule(D("60000.00"), terms, D0)


# --- frozen reference vectors (ADR-0010) -----------------------------------------------------


def test_reference_vector_reducing_balance_15_percent_with_fee() -> None:
    schedule = sixty_thousand("REDUCING_BALANCE", "15", processing_fee_inr=D("500.00"))
    assert amounts(schedule, "installment_inr") == ["10442.03"] * 5 + ["10442.02"]
    # Interest on the opening balance at 1.25% a month, half-up to the paisa.
    assert amounts(schedule, "interest_inr") == [
        "750.00",
        "628.85",
        "506.18",
        "381.99",
        "256.24",
        "128.91",
    ]
    assert schedule.installments[-1].principal_inr == D("10313.11")
    assert schedule.total_interest_inr == D("2652.17")
    assert schedule.total_installments_inr == D("62652.17")
    assert schedule.total_outlay_inr == D("63152.17")  # + 500.00 processing fee
    assert schedule.extra_cost_over_cash_inr == D("3152.17")
    assert schedule.financed_principal_inr == D("60000.00")
    assert schedule.subvention_discount_inr == D("0.00")
    assert schedule.total_gst_inr == D("0.00")
    assert schedule.monthly_installment_inr == D("10442.03")


def test_reference_vector_flat_rate_10_percent() -> None:
    schedule = sixty_thousand("FLAT_RATE", "10")
    assert amounts(schedule, "installment_inr") == ["10500.00"] * 6
    assert amounts(schedule, "principal_inr") == ["10000.00"] * 6
    assert amounts(schedule, "interest_inr") == ["500.00"] * 6
    assert schedule.total_interest_inr == D("3000.00")
    assert schedule.total_outlay_inr == D("63000.00")
    assert schedule.extra_cost_over_cash_inr == D("3000.00")


def test_reference_vector_no_cost_emi_15_percent() -> None:
    schedule = sixty_thousand("NO_COST_EMI", "15")
    assert schedule.subvention_discount_inr == D("2539.90")
    assert schedule.financed_principal_inr == D("57460.10")  # P_loan
    assert amounts(schedule, "installment_inr") == ["10000.00"] * 5 + ["10000.01"]
    assert amounts(schedule, "interest_inr") == [
        "718.25",
        "602.23",
        "484.76",
        "365.82",
        "245.39",
        "123.46",
    ]
    assert schedule.total_interest_inr == D("2539.91")
    assert schedule.total_outlay_inr == D("60000.01")
    assert schedule.extra_cost_over_cash_inr == D("0.01")
    assert schedule.total_gst_inr == D("0.00")


def test_reference_vector_no_cost_emi_with_gst_on_each_months_interest() -> None:
    schedule = sixty_thousand("NO_COST_EMI", "15", apply_gst_on_interest=True)
    # 18% of each month's interest, half-up: 129.285 -> 129.29, 108.4014 -> 108.40, ...
    assert amounts(schedule, "gst_inr") == ["129.29", "108.40", "87.26", "65.85", "44.17", "22.22"]
    assert schedule.total_gst_inr == D("457.19")  # 18% of the 2539.91 total would be 457.18
    assert schedule.total_outlay_inr == D("60457.20")
    assert schedule.installments[0].total_payment_inr == D("10129.29")
    assert amounts(schedule, "installment_inr") == ["10000.00"] * 5 + ["10000.01"]


# --- 0%, dates, down payment and fee ---------------------------------------------------------


@pytest.mark.parametrize("mode", EMI_MODES)
def test_zero_percent_interest_is_handled_in_every_mode(mode: EmiMode) -> None:
    schedule = sixty_thousand(mode, "0", processing_fee_inr=D("99.00"))
    assert amounts(schedule, "installment_inr") == ["10000.00"] * 6
    assert schedule.total_interest_inr == D("0.00")
    assert schedule.subvention_discount_inr == D("0.00")
    assert schedule.financed_principal_inr == D("60000.00")
    assert schedule.total_outlay_inr == D("60099.00")
    # An amount that does not divide evenly: 100000.00 / 3 = 33333.33 + 33333.33 + 33333.34.
    uneven = build_schedule(D("100000.00"), EmiTerms(mode, 3, D("0")), D0)
    assert amounts(uneven, "installment_inr") == ["33333.33", "33333.33", "33333.34"]


def test_due_dates_are_month_clamped_from_the_purchase_date_without_drift() -> None:
    schedule = build_schedule(
        D("12000.00"), EmiTerms("REDUCING_BALANCE", 5, D("12")), date(2026, 1, 31)
    )
    assert [item.due_date for item in schedule.installments] == [
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
        date(2026, 5, 31),
        date(2026, 6, 30),
    ]
    assert schedule.first_due_date == date(2026, 2, 28)
    assert schedule.last_due_date == date(2026, 6, 30)


def test_down_payment_reduces_the_financed_amount_and_counts_in_the_outlay() -> None:
    terms = EmiTerms(
        "REDUCING_BALANCE",
        12,
        D("12"),
        down_payment_inr=D("10000.00"),
        processing_fee_inr=D("499.99"),
    )
    schedule = build_schedule(D("60000.00"), terms, D0)
    assert schedule.financed_principal_inr == D("50000.00")
    assert sum(i.principal_inr for i in schedule.installments) == D("50000.00")
    assert schedule.total_outlay_inr == (
        D("10000.00") + schedule.total_installments_inr + D("499.99")
    )
    assert schedule.extra_cost_over_cash_inr == schedule.total_outlay_inr - D("60000.00")
    # 50000 at 1% a month for 12 months: EMI = 500 * 1.01^12 / (1.01^12 - 1) = 4442.4396...
    assert schedule.monthly_installment_inr == D("4442.44")


def test_a_120_month_loan_at_100_percent_is_exact_and_fully_repaid() -> None:
    terms = EmiTerms("REDUCING_BALANCE", 120, D("100"), apply_gst_on_interest=True)
    schedule = build_schedule(D("60000.00"), terms, D0)
    assert len(schedule.installments) == 120
    assert schedule.last_due_date == date(2036, 3, 15)
    assert sum(i.principal_inr for i in schedule.installments) == D("60000.00")
    assert schedule.installments[-1].closing_principal_inr == D("0.00")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"tenure_months": 0}, "tenure_months"),
        ({"tenure_months": 121}, "tenure_months"),
        ({"tenure_months": True}, "tenure_months"),
        ({"annual_interest_rate_pct": D("-0.001")}, "0..100"),
        ({"annual_interest_rate_pct": D("100.001")}, "0..100"),
        ({"annual_interest_rate_pct": D("12.3456")}, "3 decimals"),
        ({"annual_interest_rate_pct": D("NaN")}, "0..100"),
        ({"down_payment_inr": D("-0.01")}, "down_payment_inr"),
        ({"down_payment_inr": D("1.001")}, "paise"),
        ({"processing_fee_inr": D("-1.00")}, "processing_fee_inr"),
        ({"mode": "BALLOON"}, "mode"),
    ],
)
def test_invalid_terms_are_refused(changes: dict[str, Any], message: str) -> None:
    values: dict[str, Any] = {
        "mode": "REDUCING_BALANCE",
        "tenure_months": 6,
        "annual_interest_rate_pct": D("15"),
    }
    with pytest.raises(ValueError, match=message):
        EmiTerms(**(values | changes))


def test_purchase_amount_and_down_payment_are_checked_against_each_other() -> None:
    terms = EmiTerms("FLAT_RATE", 6, D("10"), down_payment_inr=D("60000.00"))
    with pytest.raises(ValueError, match="below purchase_amount_inr"):
        build_schedule(D("60000.00"), terms, D0)
    with pytest.raises(ValueError, match="greater than 0"):
        build_schedule(D("0.00"), EmiTerms("FLAT_RATE", 6, D("10")), D0)
    with pytest.raises(ValueError, match="paise"):
        build_schedule(D("100.005"), EmiTerms("FLAT_RATE", 6, D("10")), D0)


# --- an independent oracle: textbook formulas at 120-digit precision -------------------------


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _monthly_interest(balance: Decimal, pct: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 120
        return _cents(balance * pct / 1200)


def _oracle(amount: Decimal, mode: EmiMode, pct: Decimal, months: int) -> dict[str, Decimal]:
    with localcontext() as ctx:
        ctx.prec = 120
        r = pct / 1200
        growth = (1 + r) ** months
        if mode == "FLAT_RATE":
            total_interest = _cents(amount * r * months)
            return {
                "principal": _cents(amount / months),
                "interest": _cents(total_interest / months),
                "total_interest": total_interest,
            }
        loan = (
            amount
            if r == 0 or mode == "REDUCING_BALANCE"
            else _cents(amount / months * (1 - 1 / growth) / r)
        )
        emi = _cents(loan / months) if r == 0 else _cents(loan * r * growth / (growth - 1))
        return {"loan": loan, "emi": emi}


def test_random_schedules_match_the_textbook_formulas_and_keep_every_invariant() -> None:
    rng = random.Random(8)  # noqa: S311 - deterministic sample, not crypto
    for _ in range(400):
        mode: EmiMode = rng.choice(EMI_MODES)
        amount = D(rng.randint(100_000, 1_000_000_000)) / 100  # 1000.00 .. 10,000,000.00
        down = D(rng.randint(0, int(amount * 50))) / 100  # below half the price
        months = rng.randint(1, 120)
        pct = D(rng.randint(0, 100_000)) / 1000  # 0.000 .. 100.000
        terms = EmiTerms(
            mode,
            months,
            pct,
            down_payment_inr=down,
            processing_fee_inr=D(rng.randint(0, 99_999)) / 100,
            apply_gst_on_interest=rng.random() < 0.5,
        )
        schedule = build_schedule(amount, terms, D0)
        items = schedule.installments
        to_finance = amount - down
        oracle = _oracle(to_finance, mode, pct, months)
        if mode == "FLAT_RATE":
            assert schedule.total_interest_inr == oracle["total_interest"]
            principal_left, interest_left = to_finance, oracle["total_interest"]
            for item in items[:-1]:  # never more than is left of either part
                assert item.principal_inr == min(oracle["principal"], principal_left)
                assert item.interest_inr == min(oracle["interest"], interest_left)
                principal_left -= item.principal_inr
                interest_left -= item.interest_inr
        else:
            assert schedule.financed_principal_inr == oracle["loan"]
            for item in items[:-1]:  # never more than balance + interest
                assert item.interest_inr == _monthly_interest(item.opening_principal_inr, pct)
                assert item.installment_inr == min(
                    oracle["emi"], item.opening_principal_inr + item.interest_inr
                )
        assert schedule.financed_principal_inr + schedule.subvention_discount_inr == to_finance
        assert sum(i.principal_inr for i in items) == schedule.financed_principal_inr
        assert items[0].opening_principal_inr == schedule.financed_principal_inr
        assert items[-1].closing_principal_inr == 0
        for previous, item in itertools.pairwise(items):
            assert item.opening_principal_inr == previous.closing_principal_inr
        for item in items:
            assert min(item.principal_inr, item.interest_inr, item.gst_inr) >= 0
            assert item.installment_inr == item.principal_inr + item.interest_inr
            assert item.gst_inr == (
                _cents(item.interest_inr * D("0.18")) if terms.apply_gst_on_interest else 0
            )
            assert item.total_payment_inr == item.installment_inr + item.gst_inr
            for field in fields(item):
                value = getattr(item, field.name)
                if field.name.endswith("_inr"):
                    assert isinstance(value, Decimal)
                    assert value == value.quantize(CENT)
        assert (
            schedule.total_outlay_inr
            == (down + schedule.total_installments_inr + terms.processing_fee_inr)
            + schedule.total_gst_inr
        )


# --- the simulator: baselines ----------------------------------------------------------------


def params(*, horizon: int = 30, buffer: str = "10000.00") -> ProjectionParams:
    return ProjectionParams(
        as_of=AS_OF,
        profile_timezone=TZ,
        horizon_days=horizon,
        income_certainty="CONFIRMED_ONLY",
        safety_buffer_inr=D(buffer),
    )


def snapshot(balance: str) -> SnapshotInput:
    boundary = normalize_boundary(
        snapshot_date=D0,
        boundary_mode="START_OF_DAY",
        snapshot_time_at=None,
        snapshot_timezone=TZ,
    )
    return SnapshotInput(
        id=uid(),
        account_id=ACCOUNT,
        balance_inr=D(balance),
        boundary_mode="START_OF_DAY",
        cutoff_rank=boundary.cutoff_rank,
        snapshot_date=D0,
        normalized_effective_at=boundary.normalized_effective_at,
        created_at=AS_OF - timedelta(hours=1),
    )


def flow(kind: str, amount: str, on: date) -> OccurrenceInput:
    return OccurrenceInput(
        id=uid(),
        account_id=ACCOUNT,
        title="Salary" if kind == "INCOME" else "Bill",
        occurrence_type=kind,
        expected_date=on,
        expected_amount_inr=D(amount),
        status="PENDING",
        certainty="CONFIRMED" if kind == "INCOME" else None,
    )


def earmark(amount: str, on: date) -> EarmarkInput:
    return EarmarkInput(uid(), uid(), "Emergency fund", on, D(amount), "PLANNED")


def baseline(
    opening: str = "100000.00",
    *flows: OccurrenceInput,
    earmarks: tuple[EarmarkInput, ...] = (),
    horizon: int = 30,
    buffer: str = "10000.00",
) -> Projection:
    inputs = CashflowInputs(
        accounts=[AccountInput(ACCOUNT, "Savings", "BANK_SAVINGS")],
        snapshots=[snapshot(opening)],
        occurrences=list(flows),
        earmarks=list(earmarks),
    )
    return project(inputs, params(horizon=horizon, buffer=buffer))


def troughs(projection: Projection, offset: int) -> tuple[Decimal, Decimal]:
    point = projection.points[offset]
    assert point.date == day(offset)
    return point.trough_liquid_inr, point.trough_unencumbered_inr


def standard_baseline(*extra: OccurrenceInput) -> Projection:
    # 100000 today, 5000 earmarked today (U = L - 5000), a 20000 bill on day 10, a 30000
    # salary on day 20. Troughs L / U: days 0-9 100000 / 95000; days 10-19 80000 / 75000;
    # day 20 80000 / 75000 (outflows first, then the salary); days 21-37 110000 / 105000.
    return baseline(
        "100000.00",
        flow("EXPENSE", "20000.00", day(10)),
        flow("INCOME", "30000.00", day(20)),
        *extra,
        earmarks=(earmark("5000.00", D0),),
    )


# --- window, overlay and Cash Now ------------------------------------------------------------


def test_target_date_must_be_within_d0_and_the_horizon() -> None:
    base = baseline()
    for target in (day(-1), day(31)):
        with pytest.raises(TargetDateOutOfRangeError, match=r"2026-03-15 \.\. 2026-04-14"):
            simulate(base, Purchase(D("1.00"), target))
    assert issubclass(TargetDateOutOfRangeError, ValueError)
    assert simulate(base, Purchase(D("1.00"), day(0))).cash_now.status == "SAFE"
    assert simulate(base, Purchase(D("1.00"), day(30))).cash_now.status == "SAFE"
    with pytest.raises(ValueError, match="greater than 0"):
        Purchase(D("0.00"), D0)


def test_cash_now_lowers_both_curves_from_the_purchase_day_on() -> None:
    base = standard_baseline()
    result = simulate(base, Purchase(D("50000.00"), day(5)))
    cash = result.cash_now.projection
    assert troughs(cash, 4) == (D("100000.00"), D("95000.00"))  # before the purchase: unchanged
    assert troughs(cash, 5) == (D("50000.00"), D("45000.00"))
    assert troughs(cash, 10) == (D("30000.00"), D("25000.00"))  # 80000 / 75000 - 50000
    assert troughs(cash, 37) == (D("60000.00"), D("55000.00"))
    sts = result.cash_now.sts
    assert sts.min_liquid_balance_inr == D("30000.00")
    assert sts.min_unencumbered_balance_inr == D("25000.00")
    assert sts.binding_trough_date == day(10)
    assert sts.safe_to_spend_inr == D("15000.00")  # 25000 - 10000 buffer
    assert not sts.horizon_cliff.triggered
    assert (result.cash_now.breaches_buffer, result.cash_now.causes_shortfall) == (False, False)
    assert result.cash_now.status == "SAFE"
    # The baseline outcome is reported unchanged beside it.
    assert result.baseline.sts.safe_to_spend_inr == D("65000.00")  # 75000 - 10000
    assert result.baseline.status == "SAFE"
    assert result.emi is None


@pytest.mark.parametrize(
    ("amount", "extra", "status", "flags"),
    [
        ("50000.00", (), "SAFE", (False, False)),
        # Day 10: U 75000 - 70000 = 5000 < 10000 buffer; L 80000 - 70000 = 10000 >= 0.
        ("70000.00", (), "BREACHES_BUFFER", (True, False)),
        # Day 10: L 80000 - 90000 = -10000 < 0 (the buffer is breached as well).
        ("90000.00", (), "SHORTFALL", (True, True)),
        # A 60000 bill on day 33 (in the 7-day lookahead): the window falls to
        # 105000 - 60000 - 50000 = -5000, below the horizon trough of 25000.
        ("50000.00", (("EXPENSE", "60000.00", 33),), "CLIFF_WARNING", (False, False)),
    ],
)
def test_cash_now_status_precedence(
    amount: str,
    extra: tuple[tuple[str, str, int], ...],
    status: str,
    flags: tuple[bool, bool],
) -> None:
    base = standard_baseline(*(flow(kind, value, day(offset)) for kind, value, offset in extra))
    outcome = simulate(base, Purchase(D(amount), day(5))).cash_now
    assert outcome.status == status
    assert (outcome.breaches_buffer, outcome.causes_shortfall) == flags
    assert outcome.sts.horizon_cliff.triggered is (status == "CLIFF_WARNING")


def test_same_day_collisions_are_recomputed_on_the_simulated_curve() -> None:
    base = baseline("100000.00", flow("INCOME", "50000.00", day(3)))
    assert not base.points[3].same_day_collision
    outcome = simulate(base, Purchase(D("95000.00"), day(3))).cash_now
    point = outcome.projection.points[3]
    # Trough 100000 - 95000 = 5000 < 10000 buffer <= 55000 close (the salary lands after).
    assert (point.trough_unencumbered_inr, point.closing_unencumbered_inr) == (
        D("5000.00"),
        D("55000.00"),
    )
    assert point.same_day_collision
    assert outcome.status == "BREACHES_BUFFER"


def test_overlay_refuses_days_outside_the_projection_and_negative_amounts() -> None:
    base = baseline()
    with pytest.raises(ValueError, match="outside"):
        overlay_outflows(base, {day(38): D("1.00")})  # lookahead ends on day 37
    with pytest.raises(ValueError, match="outside"):
        overlay_outflows(base, {day(-1): D("1.00")})
    with pytest.raises(ValueError, match="non-negative"):
        overlay_outflows(base, {day(1): D("-1.00")})
    assert overlay_outflows(base, {}) == base


# --- Delayed Purchase ------------------------------------------------------------------------


def test_delayed_purchase_waits_until_after_the_salary_day() -> None:
    # 30000 today, buffer 10000, salary 50000 on day 7. U troughs: days 0-7 30000 (the salary
    # lands after day 7's trough), days 8-30 80000. 40000 fits only from day 8:
    # 80000 - 40000 = 40000 >= 10000, while day 7 gives 30000 - 40000 = -10000.
    base = baseline("30000.00", flow("INCOME", "50000.00", day(7)))
    result = simulate(base, Purchase(D("40000.00"), day(2)))
    assert result.cash_now.status == "SHORTFALL"  # day 2: 30000 - 40000 = -10000
    delayed = result.delayed
    assert delayed.earliest_safe_date == day(8)
    assert delayed.delay_days == 6
    assert delayed.outcome is not None
    assert troughs(delayed.outcome.projection, 8) == (D("40000.00"), D("40000.00"))
    assert delayed.outcome.sts.min_unencumbered_balance_inr == D("30000.00")  # days 0-7
    assert delayed.outcome.sts.safe_to_spend_inr == D("20000.00")
    assert delayed.outcome.status == "SAFE"


def test_delayed_purchase_is_the_target_date_when_paying_now_is_safe() -> None:
    result = simulate(baseline(), Purchase(D("20000.00"), day(4)))
    assert result.delayed.earliest_safe_date == day(4)
    assert result.delayed.delay_days == 0
    assert result.delayed.outcome == result.cash_now


@pytest.mark.parametrize("target", [2, 26])
def test_no_safe_date_when_the_baseline_already_breaches_the_buffer(target: int) -> None:
    # A 95000 bill on day 25 leaves U at 5000 < 10000: buying earlier only deepens it and
    # buying later cannot undo it.
    base = baseline("100000.00", flow("EXPENSE", "95000.00", day(25)))
    result = simulate(base, Purchase(D("0.01"), day(target)))
    assert result.baseline.status == "BREACHES_BUFFER"
    assert result.delayed.earliest_safe_date is None
    assert result.delayed.delay_days is None
    assert result.delayed.outcome is None


def test_a_later_bill_inside_the_horizon_still_counts_for_the_delayed_date() -> None:
    # 50000 today, buffer 0, salary 100000 on day 5, rent 120000 on day 20. U troughs:
    # days 0-5 50000, days 6-19 150000, days 20-30 30000. Whatever the day, the purchase
    # still sits before day 20's trough of 30000.
    base = baseline(
        "50000.00",
        flow("INCOME", "100000.00", day(5)),
        flow("EXPENSE", "120000.00", day(20)),
        buffer="0.00",
    )
    assert simulate(base, Purchase(D("40000.00"), day(1))).delayed.earliest_safe_date is None
    fits = simulate(base, Purchase(D("30000.00"), day(1))).delayed
    assert (fits.earliest_safe_date, fits.delay_days) == (day(1), 0)


def test_no_safe_date_when_the_amount_never_fits() -> None:
    # 100000 - 95000 = 5000 < 10000 on every day.
    result = simulate(baseline(), Purchase(D("95000.00"), day(1)))
    assert result.cash_now.status == "BREACHES_BUFFER"
    assert result.delayed.earliest_safe_date is None


# --- Hypothetical EMI: horizon separation (ADR-0010) -----------------------------------------


def _loan() -> EmiTerms:
    return EmiTerms(
        "REDUCING_BALANCE",
        120,
        D("12"),
        down_payment_inr=D("10000.00"),
        processing_fee_inr=D("500.00"),
        apply_gst_on_interest=True,
    )


def test_a_120_month_loan_is_reported_whole_but_overlaid_only_inside_a_30_day_window() -> None:
    result = simulate(baseline(), Purchase(D("60000.00"), D0, _loan()))
    assert result.emi is not None
    plan = result.emi
    schedule = plan.schedule
    assert len(schedule.installments) == 120  # the full amortisation
    # 50000 at 1% a month over 120 months: EMI = 500 * 1.01^120 / (1.01^120 - 1) = 717.3547...
    assert schedule.monthly_installment_inr == D("717.35")
    first = schedule.installments[0]
    assert first.due_date == date(2026, 4, 15)  # day 31: inside the lookahead (days 31-37)
    assert (first.interest_inr, first.gst_inr) == (D("500.00"), D("90.00"))
    assert first.total_payment_inr == D("807.35")
    assert plan.upfront_outflow_inr == D("10500.00")  # down payment + processing fee
    assert (
        plan.installments_in_horizon_count,
        plan.installments_in_lookahead_count,
        plan.installments_beyond_window_count,
    ) == (0, 1, 119)
    assert plan.installment_windows[:2] == ("LOOKAHEAD", "BEYOND")
    curve = plan.outcome.projection
    assert len(curve.points) == 38  # d0 .. d0 + 37, whatever the loan's length
    assert troughs(curve, 0) == (D("89500.00"), D("89500.00"))  # 100000 - 10500 today
    assert troughs(curve, 30) == (D("89500.00"), D("89500.00"))
    assert troughs(curve, 31) == (D("88692.65"), D("88692.65"))  # - 807.35 on day 31
    sts = plan.outcome.sts
    assert sts.safe_to_spend_inr == D("79500.00")  # 89500 - 10000 buffer, over the horizon
    # The instalment in the lookahead goes deeper than the horizon trough: the cliff rule.
    assert sts.horizon_cliff.triggered
    assert sts.horizon_cliff.lookahead_min_unencumbered_inr == D("88692.65")
    assert plan.outcome.status == "CLIFF_WARNING"


def test_a_365_day_horizon_takes_twelve_instalments_and_stops_at_day_372() -> None:
    base = baseline(horizon=365)
    plan = simulate(base, Purchase(D("60000.00"), D0, _loan())).emi
    assert plan is not None
    assert len(plan.outcome.projection.points) == 373  # d0 .. d0 + 372
    # Months 1-12 fall on 15 Apr 2026 .. 15 Mar 2027 (day 365); month 13 is day 396.
    assert (
        plan.installments_in_horizon_count,
        plan.installments_in_lookahead_count,
        plan.installments_beyond_window_count,
    ) == (12, 0, 108)
    assert plan.installment_windows[11:13] == ("HORIZON", "BEYOND")
    paid = sum((i.total_payment_inr for i in plan.schedule.installments[:12]), D("0.00"))
    l_end, _ = troughs(plan.outcome.projection, 372)
    assert l_end == D("100000.00") - D("10500.00") - paid


def test_without_a_down_payment_or_fee_nothing_leaves_on_the_purchase_date() -> None:
    terms = EmiTerms("NO_COST_EMI", 6, D("15"))
    plan = simulate(baseline(), Purchase(D("60000.00"), day(2), terms)).emi
    assert plan is not None
    assert plan.upfront_outflow_inr == D("0.00")
    assert troughs(plan.outcome.projection, 2) == (D("100000.00"), D("100000.00"))
    # Bought on 17 Mar (day 2): the first instalment is due on 17 Apr (day 33, in the lookahead).
    assert plan.schedule.first_due_date == day(33)
    assert troughs(plan.outcome.projection, 33) == (D("90000.00"), D("90000.00"))
    assert plan.installments_in_lookahead_count == 1
    assert plan.installments_beyond_window_count == 5


# --- read-only -------------------------------------------------------------------------------


def test_simulation_never_changes_the_baseline_or_its_inputs() -> None:
    inputs = CashflowInputs(
        accounts=[AccountInput(ACCOUNT, "Savings", "BANK_SAVINGS")],
        snapshots=[snapshot("100000.00")],
        occurrences=[flow("EXPENSE", "20000.00", day(10)), flow("INCOME", "30000.00", day(20))],
        earmarks=[earmark("5000.00", D0)],
    )
    base = project(inputs, params())
    inputs_before, base_before = copy.deepcopy(inputs), copy.deepcopy(base)
    for target in (day(0), day(5), day(30)):
        simulate(base, Purchase(D("70000.00"), target, _loan()))
    assert base == base_before
    assert inputs == inputs_before
    assert project(inputs, params()) == base
