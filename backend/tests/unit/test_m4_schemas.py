"""Milestone 4 request/response models: positive money, transactions, transfers, decisions."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.api.v1.schemas.money import PositiveInrAmount
from app.api.v1.schemas.snapshot_decisions import DecisionUpsert
from app.api.v1.schemas.transactions import (
    TransactionCreate,
    TransactionResponse,
    TransactionUpdate,
    VoidRequest,
)
from app.api.v1.schemas.transfers import TransferCreate
from app.models.transaction import DIRECTION_BY_TYPE, TRANSFER_TXN_TYPES, TXN_TYPES
from app.services.transactions import CATEGORY_KIND_BY_TYPE


class Positive(BaseModel):
    value: PositiveInrAmount


@pytest.mark.parametrize(("raw", "expected"), [("0.01", "0.01"), ("7", "7.00"), (12, "12.00")])
def test_positive_amounts(raw: Any, expected: str) -> None:
    assert Positive.model_validate({"value": raw}).model_dump(mode="json") == {"value": expected}


@pytest.mark.parametrize(
    "raw", ["0", "0.00", "-0.01", "-5", "1.001", 1.5, True, "1e3", "NaN", "1000000000000"]
)
def test_positive_amounts_reject(raw: Any) -> None:
    with pytest.raises(ValidationError):
        Positive.model_validate({"value": raw})


def _create(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "account_id": str(uuid.uuid4()),
        "txn_type": "EXPENSE",
        "amount_inr": "10.00",
        "txn_date": "2026-03-01",
        "merchant_or_title": "Tea",
    }
    values.update(overrides)
    return values


def test_transaction_create_defaults_and_normalisation() -> None:
    model = TransactionCreate.model_validate(_create(note="   ", merchant_or_title=" Tea "))
    assert model.status == "POSTED"
    assert model.note is None
    assert model.merchant_or_title == "Tea"
    assert model.amount_inr == Decimal("10.00")
    assert model.category_id is None


@pytest.mark.parametrize(
    "override",
    [
        {"txn_type": "TRANSFER_OUT"},
        {"txn_type": "TRANSFER_IN"},
        {"direction": "DEBIT"},
        {"status": "VOIDED"},
        {"txn_date": "1999-12-31"},
        {"txn_date": "3000-01-01"},
        {"txn_time_at": "2026-03-01T10:00:00"},
        {"merchant_or_title": ""},
    ],
)
def test_transaction_create_rejects(override: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TransactionCreate.model_validate(_create(**override))


def test_transaction_update_tracks_only_sent_fields() -> None:
    update = TransactionUpdate.model_validate({"note": None, "amount_inr": "5"})
    assert update.changes() == {"amount_inr": Decimal("5.00"), "note": None}
    assert TransactionUpdate.model_validate({"category_id": None}).changes() == {
        "category_id": None
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"amount_inr": None},
        {"txn_date": None},
        {"merchant_or_title": None},
        {"status": None},
        {"status": "VOIDED"},
        {"txn_type": "INCOME"},
        {"account_id": str(uuid.uuid4())},
    ],
)
def test_transaction_update_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TransactionUpdate.model_validate(body)


def test_void_request() -> None:
    assert VoidRequest.model_validate({}).void_reason is None
    assert VoidRequest.model_validate({"void_reason": "  "}).void_reason is None
    assert VoidRequest.model_validate({"void_reason": " dup "}).void_reason == "dup"
    with pytest.raises(ValidationError):
        VoidRequest.model_validate({"void_reason": "x" * 201})


def test_transfer_create() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    body = {
        "from_account_id": a,
        "to_account_id": b,
        "amount_inr": "1",
        "transfer_date": "2026-01-01",
    }
    assert TransferCreate.model_validate(body).amount_inr == Decimal("1.00")
    with pytest.raises(ValidationError, match="different accounts"):
        TransferCreate.model_validate({**body, "to_account_id": a})
    with pytest.raises(ValidationError):
        TransferCreate.model_validate({**body, "amount_inr": "0"})


def test_decision_upsert() -> None:
    assert DecisionUpsert.model_validate({"decision": "INCLUDED_IN_SNAPSHOT"}).reason is None
    with pytest.raises(ValidationError):
        DecisionUpsert.model_validate({"decision": "INCLUDED"})


def test_response_timestamps_are_utc_z() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime(2026, 3, 1, 14, 30, tzinfo=ist)
    response = TransactionResponse(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        category_id=None,
        transfer_id=None,
        txn_type="EXPENSE",
        direction="DEBIT",
        amount_inr=Decimal("1.50"),
        txn_date=date(2026, 3, 1),
        txn_time_at=now,
        merchant_or_title="x",
        note=None,
        status="POSTED",
        voided_at=None,
        void_reason=None,
        import_batch_id=None,
        created_at=now.astimezone(UTC),
        updated_at=now,
    ).model_dump(mode="json")
    assert response["txn_time_at"] == "2026-03-01T09:00:00Z"
    assert response["updated_at"] == "2026-03-01T09:00:00Z"
    assert response["amount_inr"] == "1.50"


def test_direction_and_category_rules_cover_every_type() -> None:
    assert set(DIRECTION_BY_TYPE) == set(TXN_TYPES)
    assert set(CATEGORY_KIND_BY_TYPE) == set(TXN_TYPES) - set(TRANSFER_TXN_TYPES)
    assert CATEGORY_KIND_BY_TYPE == {"EXPENSE": "EXPENSE", "REFUND": "EXPENSE", "INCOME": "INCOME"}
