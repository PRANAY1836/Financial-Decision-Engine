"""Deterministic 0-100 scoring of transactions against a scheduled occurrence (ADR-0009).

Pure: no I/O, no clock, no floats (``Decimal`` and ``Fraction`` only).

Eligible transactions are non-voided, are not transfer legs, and have the same
type as the occurrence (``EXPENSE`` <-> ``EXPENSE``, ``INCOME`` <-> ``INCOME``).
Each eligible transaction scores four components:

==================  =====================================================
Amount   (0-45)     exact 45; within +-2% 35; +-5% 25; +-10% 15; else 0
                    (percent of the occurrence's expected amount, inclusive)
Date     (0-30)     same day 30; 1-2 days 24; 3-5 days 16; 6-10 days 8; else 0
Account  (0-15)     same account 15; else 0
Category/title      same (non-null) category 6, plus title token overlap
(0-10)              0-4, capped at 10
==================  =====================================================

Title token overlap: both titles are case-folded and split into alphanumeric
tokens of two or more characters; the overlap coefficient
``|A & B| / min(|A|, |B|)`` (0 if either side is empty) is scaled to 0-4 and
rounded down.

Bands: ``HIGH`` (>= 85), ``MEDIUM`` (60-84), ``LOW`` (40-59). A score below 40
is not a candidate. Candidates are sorted descending by ``(score,
date_proximity, amount_proximity, transaction_id)``, where the proximities are
the negated day distance and absolute amount difference (closer sorts first)
and ``transaction_id`` is compared as its canonical string.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Final
from uuid import UUID

AMOUNT_BANDS: Final = ((Decimal(2), 35), (Decimal(5), 25), (Decimal(10), 15))
AMOUNT_EXACT_POINTS: Final = 45
DATE_BANDS: Final = ((0, 30), (2, 24), (5, 16), (10, 8))
ACCOUNT_POINTS: Final = 15
CATEGORY_POINTS: Final = 6
TITLE_MAX_POINTS: Final = 4
CATEGORY_TITLE_CAP: Final = 10

HIGH_MIN: Final = 85
MEDIUM_MIN: Final = 60
LOW_MIN: Final = 40

MATCHABLE_TYPES: Final = ("EXPENSE", "INCOME")

_TOKEN = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class OccurrenceFacts:
    occurrence_type: str
    expected_date: date
    expected_amount_inr: Decimal
    account_id: UUID
    category_id: UUID | None
    title: str


@dataclass(frozen=True, slots=True)
class TransactionFacts:
    transaction_id: UUID
    txn_type: str
    status: str
    transfer_id: UUID | None
    txn_date: date
    amount_inr: Decimal
    account_id: UUID
    category_id: UUID | None
    merchant_or_title: str


@dataclass(frozen=True, slots=True)
class MatchScore:
    transaction_id: UUID
    score: int
    band: str | None  # None below LOW_MIN (not a candidate)
    amount_points: int
    date_points: int
    account_points: int
    category_title_points: int
    date_distance_days: int
    amount_difference_inr: Decimal


def is_eligible(occurrence: OccurrenceFacts, txn: TransactionFacts) -> bool:
    return (
        occurrence.occurrence_type in MATCHABLE_TYPES
        and txn.txn_type == occurrence.occurrence_type
        and txn.status != "VOIDED"
        and txn.transfer_id is None
    )


def amount_points(expected: Decimal, actual: Decimal) -> int:
    if expected <= 0:
        raise ValueError("expected amount must be positive")
    difference = abs(actual - expected)
    if difference == 0:
        return AMOUNT_EXACT_POINTS
    # difference / expected <= pct / 100, kept exact by cross-multiplying.
    for percent, points in AMOUNT_BANDS:
        if difference * 100 <= expected * percent:
            return points
    return 0


def date_points(expected: date, actual: date) -> int:
    distance = abs((actual - expected).days)
    for max_days, points in DATE_BANDS:
        if distance <= max_days:
            return points
    return 0


def title_tokens(title: str) -> frozenset[str]:
    return frozenset(t for t in _TOKEN.findall(title.casefold()) if len(t) >= 2)


def title_points(left: str, right: str) -> int:
    a, b = title_tokens(left), title_tokens(right)
    if not a or not b:
        return 0
    overlap = Fraction(len(a & b), min(len(a), len(b)))
    return int(overlap * TITLE_MAX_POINTS)  # floor: overlap is non-negative


def band_for(score: int) -> str | None:
    if score >= HIGH_MIN:
        return "HIGH"
    if score >= MEDIUM_MIN:
        return "MEDIUM"
    if score >= LOW_MIN:
        return "LOW"
    return None


def score_transaction(occurrence: OccurrenceFacts, txn: TransactionFacts) -> MatchScore | None:
    """The score of one transaction, or ``None`` if it is not eligible at all."""
    if not is_eligible(occurrence, txn):
        return None
    amount = amount_points(occurrence.expected_amount_inr, txn.amount_inr)
    when = date_points(occurrence.expected_date, txn.txn_date)
    account = ACCOUNT_POINTS if txn.account_id == occurrence.account_id else 0
    same_category = occurrence.category_id is not None and (
        txn.category_id == occurrence.category_id
    )
    category_title = min(
        CATEGORY_TITLE_CAP,
        (CATEGORY_POINTS if same_category else 0)
        + title_points(occurrence.title, txn.merchant_or_title),
    )
    total = amount + when + account + category_title
    return MatchScore(
        transaction_id=txn.transaction_id,
        score=total,
        band=band_for(total),
        amount_points=amount,
        date_points=when,
        account_points=account,
        category_title_points=category_title,
        date_distance_days=abs((txn.txn_date - occurrence.expected_date).days),
        amount_difference_inr=abs(txn.amount_inr - occurrence.expected_amount_inr),
    )


def _sort_key(match: MatchScore) -> tuple[int, int, Decimal, str]:
    return (
        match.score,
        -match.date_distance_days,
        -match.amount_difference_inr,
        str(match.transaction_id),
    )


def rank_candidates(
    occurrence: OccurrenceFacts, transactions: Iterable[TransactionFacts]
) -> list[MatchScore]:
    """Eligible transactions scoring >= 40, best first (deterministic order)."""
    scored = (score_transaction(occurrence, txn) for txn in transactions)
    candidates = [m for m in scored if m is not None and m.band is not None]
    candidates.sort(key=_sort_key, reverse=True)
    return candidates
