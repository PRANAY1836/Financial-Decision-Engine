"""Milestone 10 pure logic: key validation, request hashing, audit metadata sanitizing."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.core.errors import AppError
from app.core.logging import request_id_ctx
from app.services.audit import (
    ENTITY_TYPES,
    EVENT_CATALOGUE,
    EVENT_TYPES,
    current_request_id,
    sanitize_metadata,
)
from app.services.idempotency import canonical_json, request_hash, validate_key


@pytest.mark.parametrize("key", ["a", "~" * 128, "!", "550e8400-e29b-41d4-a716-446655440000"])
def test_valid_keys_are_kept_exactly(key: str) -> None:
    assert validate_key(key) == key


@pytest.mark.parametrize("key", ["", "a" * 129, "a b", "a\tb", "\x7f", "é", "a\n", " a"])
def test_invalid_keys_are_422(key: str) -> None:
    with pytest.raises(AppError) as exc:
        validate_key(key)
    assert (exc.value.status_code, exc.value.code) == (422, "INVALID_IDEMPOTENCY_KEY")


def test_request_hash_is_sha256_of_the_canonical_document() -> None:
    body = {"b": 1, "a": {"y": "2", "x": None}}
    expected = hashlib.sha256(
        b'{"body":{"a":{"x":null,"y":"2"},"b":1},"method":"POST",'
        b'"path_params":{"id":"1"},"route_template":"/api/v1/x/{id}"}'
    ).hexdigest()
    assert request_hash("POST", "/api/v1/x/{id}", {"id": "1"}, body) == expected


def test_request_hash_ignores_key_order_only() -> None:
    base = request_hash("POST", "/r/{a}/{b}", {"a": "1", "b": "2"}, {"x": 1, "y": [1, 2]})
    assert base == request_hash("POST", "/r/{a}/{b}", {"b": "2", "a": "1"}, {"y": [1, 2], "x": 1})
    for other in (
        request_hash("PUT", "/r/{a}/{b}", {"a": "1", "b": "2"}, {"x": 1, "y": [1, 2]}),
        request_hash("POST", "/r/{a}", {"a": "1", "b": "2"}, {"x": 1, "y": [1, 2]}),
        request_hash("POST", "/r/{a}/{b}", {"a": "1", "b": "3"}, {"x": 1, "y": [1, 2]}),
        request_hash("POST", "/r/{a}/{b}", {"a": "1", "b": "2"}, {"x": 1, "y": [2, 1]}),
        request_hash("POST", "/r/{a}/{b}", {"a": "1", "b": "2"}, None),
    ):
        assert other != base
    assert len(base) == 64
    assert base == base.lower()


def test_canonical_json_is_compact_and_sorted() -> None:
    assert canonical_json({"b": "₹", "a": [1, None, True]}) == '{"a":[1,null,true],"b":"₹"}'


def test_catalogue_covers_the_fourteen_events() -> None:
    assert set(EVENT_TYPES) == {
        "transaction.created",
        "transaction.voided",
        "transfer.created",
        "transfer.voided",
        "snapshot.created",
        "csv_import.committed",
        "occurrence.settled_with_txn",
        "occurrence.settled_manual",
        "occurrence.skipped",
        "savings_goal.created",
        "savings_goal.archived",
        "savings_allocation.created",
        "purchase_scenario.created",
        "purchase_scenario.archived",
    }
    assert set(ENTITY_TYPES) == {spec.entity_type for spec in EVENT_CATALOGUE.values()}
    forbidden = {"note", "notes", "title", "name", "merchant_or_title", "raw", "row", "token"}
    for spec in EVENT_CATALOGUE.values():
        assert not spec.metadata_keys & forbidden


def test_metadata_values_become_json_scalars() -> None:
    account = uuid.uuid4()
    clean = sanitize_metadata(
        "transaction.created",
        {
            "account_id": account,
            "category_id": None,
            "txn_type": "EXPENSE",
            "status": "CLEARED",
            "amount_inr": Decimal("1250.5"),
            "txn_date": date(2026, 3, 14),
        },
    )
    assert clean == {
        "account_id": str(account),
        "amount_inr": "1250.50",
        "category_id": None,
        "status": "CLEARED",
        "txn_date": "2026-03-14",
        "txn_type": "EXPENSE",
    }
    counts = sanitize_metadata("csv_import.committed", {"total_rows": 3, "skipped_rows": 0})
    assert counts == {"skipped_rows": 0, "total_rows": 3}
    flags = sanitize_metadata(
        "savings_goal.archived", {"is_archived_from": False, "is_archived_to": True}
    )
    assert flags == {"is_archived_from": False, "is_archived_to": True}


@pytest.mark.parametrize(
    ("event_type", "metadata", "error"),
    [
        ("transaction.deleted", {}, ValueError),
        ("transaction.created", {"note": "private"}, ValueError),
        ("transaction.created", {"txn_type": "x" * 65}, TypeError),
        ("transaction.created", {"txn_type": "line\nbreak"}, TypeError),
        ("transaction.created", {"amount_inr": Decimal("NaN")}, ValueError),
        ("transaction.created", {"amount_inr": 1.5}, TypeError),
        ("transaction.created", {"txn_date": datetime(2026, 3, 1, tzinfo=UTC)}, TypeError),
        ("transaction.created", {"account_id": {"nested": 1}}, TypeError),
        ("transaction.created", {"account_id": [1]}, TypeError),
        ("transaction.created", {"account_id": b"bytes"}, TypeError),
    ],
)
def test_anything_but_plain_facts_is_refused(
    event_type: str, metadata: dict[str, Any], error: type[Exception]
) -> None:
    with pytest.raises(error):
        sanitize_metadata(event_type, metadata)


def test_request_id_is_truncated_to_the_column() -> None:
    token = request_id_ctx.set("x" * 128)
    try:
        assert current_request_id() == "x" * 64
    finally:
        request_id_ctx.reset(token)
    token = request_id_ctx.set(None)
    try:
        assert current_request_id() is None
    finally:
        request_id_ctx.reset(token)
