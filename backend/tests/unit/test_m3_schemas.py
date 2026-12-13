"""Milestone 3 request/response models: money strings, snapshots, accounts, categories."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.api.v1.schemas.accounts import AccountCreate, AccountUpdate
from app.api.v1.schemas.categories import CategoryCreate, CategoryUpdate
from app.api.v1.schemas.money import InrAmount, format_inr
from app.api.v1.schemas.snapshots import SnapshotCreate, SnapshotResponse


class Amount(BaseModel):
    value: InrAmount


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12500.50", "12500.50"),
        ("12500.5", "12500.50"),
        ("0", "0.00"),
        ("-0", "0.00"),
        ("-250", "-250.00"),
        (1500, "1500.00"),
        ("999999999999.99", "999999999999.99"),
        ("-999999999999.99", "-999999999999.99"),
    ],
)
def test_inr_amounts_round_trip_as_two_decimal_strings(raw: Any, expected: str) -> None:
    dumped = Amount.model_validate({"value": raw}).model_dump(mode="json")
    assert dumped == {"value": expected}
    assert Amount.model_validate({"value": raw}).model_dump_json() == f'{{"value":"{expected}"}}'


@pytest.mark.parametrize(
    "raw",
    [12.5, True, "NaN", "Infinity", "1e3", "12.345", "1,000.00", "", "abc", "1000000000000.00"],
)
def test_invalid_inr_amounts_are_rejected(raw: Any) -> None:
    with pytest.raises(ValidationError):
        Amount.model_validate({"value": raw})


def test_format_inr_never_emits_negative_zero() -> None:
    assert format_inr(Decimal("-0.00")) == "0.00"
    assert format_inr(Decimal("-0.001")) == "0.00"


def _snapshot(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "balance_inr": "12500.50",
        "boundary_mode": "END_OF_DAY",
        "snapshot_date": "2026-12-10",
    }
    body.update(overrides)
    return body


def test_snapshot_defaults() -> None:
    parsed = SnapshotCreate.model_validate(_snapshot())
    assert parsed.balance_inr == Decimal("12500.50")
    assert parsed.balance_basis == "AVAILABLE"
    assert parsed.snapshot_timezone is None
    assert parsed.snapshot_date == date(2026, 12, 10)
    assert parsed.note is None


def test_as_of_snapshot_accepts_an_aware_timestamp() -> None:
    parsed = SnapshotCreate.model_validate(
        _snapshot(
            boundary_mode="AS_OF_TIMESTAMP",
            snapshot_time_at="2026-12-10T12:00:00+05:30",
            snapshot_timezone="Asia/Kolkata",
            balance_basis="LEDGER",
            note="  after rent  ",
        )
    )
    assert parsed.snapshot_time_at == datetime(2026, 12, 10, 6, 30, tzinfo=UTC)
    assert parsed.note == "after rent"


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"boundary_mode": "AS_OF_TIMESTAMP"}, id="as-of-without-time"),
        pytest.param(
            {"boundary_mode": "AS_OF_TIMESTAMP", "snapshot_time_at": "2026-12-10T12:00:00"},
            id="naive-time",
        ),
        pytest.param({"snapshot_time_at": "2026-12-10T12:00:00Z"}, id="time-with-end-of-day"),
        pytest.param(
            {"boundary_mode": "START_OF_DAY", "snapshot_time_at": "2026-12-10T00:00:00Z"},
            id="time-with-start-of-day",
        ),
        pytest.param({"boundary_mode": "NOON"}, id="unknown-mode"),
        pytest.param({"balance_basis": "CLEARED"}, id="unknown-basis"),
        pytest.param({"balance_inr": 12500.5}, id="json-float"),
        pytest.param({"balance_inr": "1.234"}, id="three-decimals"),
        pytest.param({"snapshot_timezone": "Mars/Olympus"}, id="bad-timezone"),
        pytest.param({"snapshot_date": "1999-12-31"}, id="date-too-early"),
        pytest.param({"note": "x" * 281}, id="note-too-long"),
        pytest.param({"cutoff_rank": 3}, id="client-cutoff-rank"),
        pytest.param({"normalized_effective_at": "2026-12-10T00:00:00Z"}, id="client-effective"),
        pytest.param({"user_id": "00000000-0000-0000-0000-000000000000"}, id="client-user-id"),
        pytest.param({"account_id": "00000000-0000-0000-0000-000000000000"}, id="client-account"),
    ],
)
def test_invalid_snapshots_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SnapshotCreate.model_validate(_snapshot(**overrides))


def test_blank_note_becomes_null() -> None:
    assert SnapshotCreate.model_validate(_snapshot(note="   ")).note is None


@pytest.mark.parametrize(
    "body",
    [
        {"name": "  HDFC Savings  ", "account_type": "BANK_SAVINGS"},
        {"name": "Wallet", "account_type": "WALLET"},
    ],
)
def test_valid_account_create(body: dict[str, Any]) -> None:
    parsed = AccountCreate.model_validate(body)
    assert parsed.name == body["name"].strip()


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "account_type": "CASH"},
        {"name": "   ", "account_type": "CASH"},
        {"name": "x" * 101, "account_type": "CASH"},
        {"name": "Card", "account_type": "CREDIT_CARD"},
        {"name": "Cash", "account_type": "CASH", "currency_code": "USD"},
        {"name": "Cash", "account_type": "CASH", "is_archived": True},
        {"name": "Cash"},
    ],
)
def test_invalid_account_create(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AccountCreate.model_validate(body)


def test_account_update_changes() -> None:
    parsed = AccountUpdate.model_validate({"is_archived": True, "name": " Renamed "})
    assert parsed.changes() == {"is_archived": True, "name": "Renamed"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": None},
        {"is_archived": None},
        {"is_archived": "true"},
        {"is_archived": 1},
        {"account_type": "LOAN"},
        {"currency_code": "INR"},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
def test_invalid_account_update(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AccountUpdate.model_validate(body)


def test_category_models() -> None:
    assert CategoryCreate.model_validate({"name": " Pets ", "kind": "EXPENSE"}).name == "Pets"
    assert CategoryUpdate.model_validate({"is_archived": False}).changes() == {"is_archived": False}
    for body in (
        {"name": "Pets", "kind": "TRANSFER"},
        {"name": "x" * 81, "kind": "INCOME"},
        {"name": "Pets", "kind": "EXPENSE", "is_system": True},
    ):
        with pytest.raises(ValidationError):
            CategoryCreate.model_validate(body)
    for update in ({}, {"kind": "INCOME"}, {"is_system": True}, {"name": None}):
        with pytest.raises(ValidationError):
            CategoryUpdate.model_validate(update)


def test_response_timestamps_are_rendered_in_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    dumped = SnapshotResponse(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        balance_inr=Decimal("1.5"),
        balance_basis="AVAILABLE",
        boundary_mode="AS_OF_TIMESTAMP",
        cutoff_rank=2,
        snapshot_date=date(2026, 12, 10),
        snapshot_time_at=datetime(2026, 12, 10, 12, 0, tzinfo=ist),
        snapshot_timezone="Asia/Kolkata",
        normalized_effective_at=datetime(2026, 12, 10, 12, 0, tzinfo=ist),
        note=None,
        created_at=datetime(2026, 12, 10, 12, 0, 1, tzinfo=ist),
    ).model_dump(mode="json")
    assert dumped["snapshot_time_at"] == "2026-12-10T06:30:00Z"
    assert dumped["normalized_effective_at"] == "2026-12-10T06:30:00Z"
    assert dumped["created_at"] == "2026-12-10T06:30:01Z"
    assert dumped["balance_inr"] == "1.50"
