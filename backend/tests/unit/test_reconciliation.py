"""ADR-0009 reconciliation scoring: 0-100 components, bands, eligibility and ordering (pure)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.domain.reconciliation import (
    OccurrenceFacts,
    TransactionFacts,
    amount_points,
    band_for,
    date_points,
    rank_candidates,
    score_transaction,
    title_points,
)

ACCOUNT = uuid.UUID(int=1)
OTHER_ACCOUNT = uuid.UUID(int=2)
CATEGORY = uuid.UUID(int=10)

OCCURRENCE = OccurrenceFacts(
    occurrence_type="EXPENSE",
    expected_date=date(2026, 3, 1),
    expected_amount_inr=Decimal("1000.00"),
    account_id=ACCOUNT,
    category_id=CATEGORY,
    title="Netflix subscription",
)


def txn(**overrides: object) -> TransactionFacts:
    base = TransactionFacts(
        transaction_id=uuid.uuid4(),
        txn_type="EXPENSE",
        status="POSTED",
        transfer_id=None,
        txn_date=date(2026, 3, 1),
        amount_inr=Decimal("1000.00"),
        account_id=ACCOUNT,
        category_id=CATEGORY,
        merchant_or_title="NETFLIX.COM subscription",
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("actual", "points"),
    [
        ("1000.00", 45),
        ("1000.01", 35),
        ("980.00", 35),  # exactly 2%
        ("1020.00", 35),
        ("1020.01", 25),
        ("950.00", 25),  # exactly 5%
        ("1050.01", 15),
        ("900.00", 15),  # exactly 10%
        ("1100.01", 0),
        ("899.99", 0),
    ],
)
def test_amount_points(actual: str, points: int) -> None:
    assert amount_points(Decimal("1000.00"), Decimal(actual)) == points


def test_amount_points_are_exact_decimal() -> None:
    # 2% of 333.33 is 6.6666: 6.66 away is inside, 6.67 is not.
    assert amount_points(Decimal("333.33"), Decimal("339.99")) == 35
    assert amount_points(Decimal("333.33"), Decimal("340.00")) == 25
    with pytest.raises(ValueError, match="positive"):
        amount_points(Decimal("0"), Decimal("1"))


@pytest.mark.parametrize(
    ("days", "points"),
    [(0, 30), (1, 24), (-2, 24), (3, 16), (-5, 16), (6, 8), (10, 8), (-10, 8), (11, 0), (40, 0)],
)
def test_date_points(days: int, points: int) -> None:
    expected = date(2026, 3, 15)
    actual = date.fromordinal(expected.toordinal() + days)
    assert date_points(expected, actual) == points


@pytest.mark.parametrize(
    ("left", "right", "points"),
    [
        ("Rent", "Rent March", 4),
        ("Netflix subscription", "NETFLIX.COM subscription", 4),
        ("Netflix subscription", "netflix", 4),
        ("House rent payment", "Rent", 4),
        ("House rent payment", "rent to landlord", 1),  # 1/3 -> 1.33 -> 1
        ("Electricity bill BESCOM", "BESCOM bill", 4),
        ("Electricity bill", "Water bill", 2),  # 1/2 -> 2
        ("Groceries", "Rent", 0),
        ("A", "A", 0),  # single-character tokens are ignored
        ("", "Rent", 0),
        ("  ", "", 0),
    ],
)
def test_title_points(left: str, right: str, points: int) -> None:
    assert title_points(left, right) == points
    assert title_points(right, left) == points  # symmetric


@pytest.mark.parametrize(
    ("score", "band"),
    [
        (100, "HIGH"),
        (85, "HIGH"),
        (84, "MEDIUM"),
        (60, "MEDIUM"),
        (59, "LOW"),
        (40, "LOW"),
        (39, None),
    ],
)
def test_bands(score: int, band: str | None) -> None:
    assert band_for(score) == band


def test_perfect_match_scores_100() -> None:
    match = score_transaction(OCCURRENCE, txn())
    assert match is not None
    assert (match.amount_points, match.date_points, match.account_points) == (45, 30, 15)
    assert match.category_title_points == 10  # 6 + 4, capped at 10
    assert (match.score, match.band) == (100, "HIGH")


def test_category_requires_a_non_null_match() -> None:
    no_category = replace(OCCURRENCE, category_id=None)
    match = score_transaction(no_category, txn(category_id=None))
    assert match is not None
    assert match.category_title_points == 4  # title only; NULL never equals NULL


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "VOIDED"},
        {"transfer_id": uuid.uuid4()},
        {"txn_type": "INCOME"},
        {"txn_type": "REFUND"},
        {"txn_type": "TRANSFER_OUT"},
    ],
)
def test_ineligible_transactions_are_never_scored(overrides: dict[str, object]) -> None:
    assert score_transaction(OCCURRENCE, txn(**overrides)) is None


def test_pending_transactions_are_eligible_and_income_matches_income() -> None:
    assert score_transaction(OCCURRENCE, txn(status="PENDING")) is not None
    income = replace(OCCURRENCE, occurrence_type="INCOME")
    assert score_transaction(income, txn(txn_type="INCOME")) is not None
    assert score_transaction(income, txn()) is None


def test_rank_excludes_below_40_and_orders_deterministically() -> None:
    best = txn()
    # Same score (amount 35 + date 24 + account 15 + 10 = 84), different proximity.
    closer_date = txn(amount_inr=Decimal("1015.00"), txn_date=date(2026, 3, 2))
    farther_date = txn(amount_inr=Decimal("1005.00"), txn_date=date(2026, 3, 3))
    closer_amount = txn(amount_inr=Decimal("1001.00"), txn_date=date(2026, 3, 2))
    low = txn(
        amount_inr=Decimal("1080.00"),
        txn_date=date(2026, 3, 5),
        account_id=OTHER_ACCOUNT,
        category_id=None,
        merchant_or_title="Netflix",
    )  # 15 + 16 + 0 + 4 = 35 -> excluded
    medium_low = txn(
        amount_inr=Decimal("1080.00"),
        txn_date=date(2026, 3, 5),
        account_id=OTHER_ACCOUNT,
    )  # 15 + 16 + 0 + 10 = 41 -> LOW
    ranked = rank_candidates(
        OCCURRENCE, [low, farther_date, medium_low, closer_date, best, closer_amount]
    )
    assert [m.transaction_id for m in ranked] == [
        best.transaction_id,
        closer_amount.transaction_id,
        closer_date.transaction_id,
        farther_date.transaction_id,
        medium_low.transaction_id,
    ]
    assert [m.score for m in ranked] == [100, 84, 84, 84, 41]
    assert [m.band for m in ranked] == ["HIGH", "MEDIUM", "MEDIUM", "MEDIUM", "LOW"]


def test_rank_ties_break_on_transaction_id_descending() -> None:
    a = txn(transaction_id=uuid.UUID(int=5))
    b = txn(transaction_id=uuid.UUID(int=9))
    ranked = rank_candidates(OCCURRENCE, [a, b])
    assert [m.transaction_id for m in ranked] == [b.transaction_id, a.transaction_id]
    assert rank_candidates(OCCURRENCE, [b, a]) == ranked  # input order does not matter
