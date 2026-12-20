"""Milestone 5 request/response models: YYYY-MM months, certainty coupling, INR strings."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.v1.schemas.budgets import (
    BudgetResponse,
    BudgetUpsert,
    format_month,
    format_percent,
    parse_month,
)
from app.api.v1.schemas.recurring import (
    OccurrenceCreate,
    OccurrenceResponse,
    RecurringRuleCreate,
    RecurringRuleUpdate,
    SettleManual,
    SkipRequest,
)
from app.core.errors import AppError
from app.repositories.budgets import BudgetSummaryRow, next_month
from app.services.budgets import summarize

ACCOUNT = str(uuid.uuid4())


def rule(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "account_id": ACCOUNT,
        "title": "Rent",
        "rule_type": "EXPENSE",
        "amount_inr": "25000.00",
        "cadence": "MONTHLY",
        "anchor_date": "2026-01-31",
    }
    body.update(overrides)
    return body


# --- months ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2026-03", date(2026, 3, 1)), ("2000-01", date(2000, 1, 1)), ("2999-12", date(2999, 12, 1))],
)
def test_parse_month(raw: str, expected: date) -> None:
    assert parse_month(raw) == expected
    assert format_month(expected) == raw


@pytest.mark.parametrize(
    "raw", ["2026-13", "2026-00", "2026-3", "26-03", "2026-03-01", "1999-12", "abcd-ef", ""]
)
def test_parse_month_rejects(raw: str) -> None:
    with pytest.raises(AppError) as exc:
        parse_month(raw)
    assert (exc.value.status_code, exc.value.code) == (422, "VALIDATION_ERROR")


def test_next_month() -> None:
    assert next_month(date(2026, 12, 1)) == date(2027, 1, 1)
    assert next_month(date(2026, 1, 1)) == date(2026, 2, 1)


# --- budgets ---------------------------------------------------------------------------------


@pytest.mark.parametrize("limit", ["1000", "1000.5", 1000, "0.01"])
def test_budget_limit_accepts_positive_inr(limit: object) -> None:
    assert BudgetUpsert.model_validate({"limit_inr": limit}).limit_inr > 0


@pytest.mark.parametrize("limit", ["0", "-1", 1000.0, True, "1e3", "1.001", "NaN", None])
def test_budget_limit_rejects(limit: object) -> None:
    with pytest.raises(ValidationError):
        BudgetUpsert.model_validate({"limit_inr": limit})


def _budget_row(limit: str, spent: str) -> BudgetSummaryRow:
    budget = SimpleNamespace(
        id=uuid.uuid4(),
        category_id=uuid.uuid4(),
        month_start=date(2026, 3, 1),
        limit_inr=Decimal(limit),
        created_at=datetime(2026, 3, 1, tzinfo=UTC),
        updated_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    return BudgetSummaryRow(budget, "Food", Decimal(spent))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("limit", "spent", "remaining", "pct", "over"),
    [
        ("600.00", "700.05", "-100.05", "116.68", True),
        ("1000.00", "0.00", "1000.00", "0.00", False),
        ("1000.00", "1000.00", "0.00", "100.00", False),
        ("3.00", "1.00", "2.00", "33.33", False),
        ("3.00", "2.00", "1.00", "66.67", False),  # half-up
        ("8.00", "0.01", "7.99", "0.13", False),  # 0.125 -> 0.13 (half-up, not banker's)
        ("100.00", "-20.00", "120.00", "-20.00", False),  # refunds exceed spending
    ],
)
def test_budget_summary(limit: str, spent: str, remaining: str, pct: str, over: bool) -> None:
    response = BudgetResponse.from_summary(summarize(_budget_row(limit, spent)))
    dumped = response.model_dump(mode="json")
    assert (dumped["spent_inr"], dumped["remaining_inr"]) == (spent, remaining)
    assert (dumped["utilization_pct"], dumped["is_over_budget"]) == (pct, over)
    assert dumped["month"] == "2026-03"
    assert dumped["created_at"] == "2026-03-01T00:00:00Z"


def test_format_percent_never_negative_zero() -> None:
    assert format_percent(Decimal("-0.00")) == "0.00"
    assert format_percent(Decimal("12.5")) == "12.50"


# --- recurring rules -------------------------------------------------------------------------


def test_rule_create_defaults() -> None:
    parsed = RecurringRuleCreate.model_validate(rule(note="  "))
    assert (parsed.certainty, parsed.end_date, parsed.note, parsed.category_id) == (
        None,
        None,
        None,
        None,
    )
    assert parsed.amount_inr == Decimal("25000.00")


@pytest.mark.parametrize("certainty", ["CONFIRMED", "ESTIMATED"])
def test_income_rule_needs_certainty(certainty: str) -> None:
    parsed = RecurringRuleCreate.model_validate(rule(rule_type="INCOME", certainty=certainty))
    assert parsed.certainty == certainty


@pytest.mark.parametrize(
    "overrides",
    [
        {"rule_type": "INCOME"},
        {"rule_type": "INCOME", "certainty": "MAYBE"},
        {"certainty": "CONFIRMED"},
        {"rule_type": "REFUND"},
        {"cadence": "DAILY"},
        {"amount_inr": "0"},
        {"amount_inr": 25000.0},
        {"end_date": "2026-01-30"},
        {"anchor_date": "1999-12-31"},
        {"title": "   "},
        {"title": "x" * 161},
        {"extra": True},
    ],
)
def test_rule_create_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RecurringRuleCreate.model_validate(rule(**overrides))


def test_rule_update_changes_only_sent_fields() -> None:
    parsed = RecurringRuleUpdate.model_validate({"is_active": False, "end_date": None})
    assert parsed.changes() == {"end_date": None, "is_active": False}


@pytest.mark.parametrize(
    "body",
    [{}, {"rule_type": "INCOME"}, {"title": None}, {"amount_inr": None}, {"is_active": None}],
)
def test_rule_update_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RecurringRuleUpdate.model_validate(body)


# --- occurrences and settlement --------------------------------------------------------------


def test_occurrence_create_certainty_coupling() -> None:
    base = {
        "account_id": ACCOUNT,
        "title": "Bonus",
        "occurrence_type": "INCOME",
        "expected_date": "2026-03-01",
        "expected_amount_inr": "100",
    }
    assert OccurrenceCreate.model_validate(base | {"certainty": "CONFIRMED"}).certainty == (
        "CONFIRMED"
    )
    with pytest.raises(ValidationError):
        OccurrenceCreate.model_validate(base)
    with pytest.raises(ValidationError):
        OccurrenceCreate.model_validate(
            base | {"occurrence_type": "EXPENSE", "certainty": "CONFIRMED"}
        )


def test_settle_manual_rejects_client_timezone_and_bad_amounts() -> None:
    ok = SettleManual.model_validate({"settled_date": "2026-03-01", "settled_amount_inr": "1"})
    assert ok.settled_amount_inr == Decimal("1")
    for bad in (
        {"settlement_timezone": "UTC"},
        {"settled_amount_inr": "0"},
        {"settled_amount_inr": 1.5},
        {"settled_date": "3000-01-01"},
    ):
        with pytest.raises(ValidationError):
            SettleManual.model_validate(
                {"settled_date": "2026-03-01", "settled_amount_inr": "1"} | bad
            )


def test_skip_note_blank_is_none() -> None:
    assert SkipRequest.model_validate({"settlement_note": "   "}).settlement_note is None
    assert SkipRequest.model_validate({}).settlement_note is None


def _occurrence(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "rule_id": None,
        "account_id": uuid.uuid4(),
        "category_id": None,
        "title": "Rent",
        "occurrence_type": "EXPENSE",
        "expected_date": date(2026, 3, 1),
        "expected_amount_inr": Decimal("25000"),
        "certainty": None,
        "status": "PENDING",
        "matched_transaction_id": None,
        "settled_date": None,
        "settled_amount_inr": None,
        "settlement_timezone": None,
        "settled_at": None,
        "settlement_note": None,
        "created_at": datetime(2026, 3, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 3, 1, tzinfo=UTC),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("status", "expected_date", "overdue"),
    [
        ("PENDING", date(2026, 3, 14), True),
        ("PENDING", date(2026, 3, 15), False),
        ("SKIPPED", date(2026, 3, 1), False),
        ("SETTLED_MANUAL_NO_TXN", date(2026, 3, 1), False),
    ],
)
def test_occurrence_is_overdue(status: str, expected_date: date, overdue: bool) -> None:
    response = OccurrenceResponse.build(
        _occurrence(status=status, expected_date=expected_date), today=date(2026, 3, 15)
    )
    dumped = response.model_dump(mode="json")
    assert dumped["is_overdue"] is overdue
    assert dumped["expected_amount_inr"] == "25000.00"
