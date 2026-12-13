"""PATCH /api/v1/me body validation and money serialisation (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.v1.schemas.profile import ProfileResponse, ProfileUpdate


def _response(buffer: Decimal) -> dict[str, Any]:
    now = datetime.now(UTC)
    return ProfileResponse(
        user_id=uuid.uuid4(),
        display_name=None,
        timezone="Asia/Kolkata",
        currency_code="INR",
        safety_buffer_inr=buffer,
        default_horizon_days=30,
        default_income_certainty="CONFIRMED_ONLY",
        created_at=now,
        updated_at=now,
    ).model_dump(mode="json")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("0"), "0.00"),
        (Decimal("0.00"), "0.00"),
        (Decimal("1500.5"), "1500.50"),
        (Decimal("999999999999.99"), "999999999999.99"),
    ],
)
def test_safety_buffer_is_serialised_as_two_decimal_string(value: Decimal, expected: str) -> None:
    dumped = _response(value)
    assert dumped["safety_buffer_inr"] == expected
    assert isinstance(dumped["safety_buffer_inr"], str)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"safety_buffer_inr": "0"}, {"safety_buffer_inr": Decimal("0")}),
        ({"safety_buffer_inr": "1500.50"}, {"safety_buffer_inr": Decimal("1500.50")}),
        ({"safety_buffer_inr": 2500}, {"safety_buffer_inr": Decimal("2500")}),
        (
            {"safety_buffer_inr": "999999999999.99"},
            {"safety_buffer_inr": Decimal("999999999999.99")},
        ),
        ({"timezone": "Asia/Kolkata"}, {"timezone": "Asia/Kolkata"}),
        ({"timezone": "UTC"}, {"timezone": "UTC"}),
        ({"default_horizon_days": 1}, {"default_horizon_days": 1}),
        ({"default_horizon_days": 365}, {"default_horizon_days": 365}),
        (
            {"default_income_certainty": "INCLUDE_ESTIMATED"},
            {"default_income_certainty": "INCLUDE_ESTIMATED"},
        ),
        ({"display_name": "  Asha  "}, {"display_name": "Asha"}),
        ({"display_name": None}, {"display_name": None}),
    ],
)
def test_valid_updates(body: dict[str, Any], expected: dict[str, Any]) -> None:
    assert ProfileUpdate.model_validate(body).changes() == expected


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="empty-body"),
        pytest.param({"safety_buffer_inr": "-0.01"}, id="negative-buffer"),
        pytest.param({"safety_buffer_inr": "10.001"}, id="three-decimal-places"),
        pytest.param({"safety_buffer_inr": "1000000000000.00"}, id="exceeds-numeric-14-2"),
        pytest.param({"safety_buffer_inr": 10.5}, id="json-float"),
        pytest.param({"safety_buffer_inr": "NaN"}, id="nan"),
        pytest.param({"safety_buffer_inr": "Infinity"}, id="infinity"),
        pytest.param({"safety_buffer_inr": "abc"}, id="not-a-number"),
        pytest.param({"safety_buffer_inr": True}, id="boolean"),
        pytest.param({"safety_buffer_inr": None}, id="null-buffer"),
        pytest.param({"timezone": "Mars/Olympus_Mons"}, id="unknown-timezone"),
        pytest.param({"timezone": "../../etc/passwd"}, id="path-timezone"),
        pytest.param({"timezone": "asia/kolkata"}, id="wrong-case-timezone"),
        pytest.param({"timezone": ""}, id="empty-timezone"),
        pytest.param({"timezone": None}, id="null-timezone"),
        pytest.param({"default_horizon_days": 0}, id="horizon-below-1"),
        pytest.param({"default_horizon_days": 366}, id="horizon-above-365"),
        pytest.param({"default_horizon_days": "30"}, id="horizon-string"),
        pytest.param({"default_horizon_days": 30.0}, id="horizon-float"),
        pytest.param({"default_horizon_days": True}, id="horizon-boolean"),
        pytest.param({"default_income_certainty": "MAYBE"}, id="bad-certainty"),
        pytest.param({"default_income_certainty": None}, id="null-certainty"),
        pytest.param({"display_name": "x" * 121}, id="display-name-too-long"),
        pytest.param({"display_name": "   "}, id="blank-display-name"),
        pytest.param({"user_id": str(uuid.uuid4())}, id="forbidden-user_id"),
        pytest.param({"currency_code": "USD"}, id="forbidden-currency_code"),
        pytest.param(
            {"deletion_requested_at": "2026-12-13T00:00:00Z"}, id="forbidden-deletion_requested_at"
        ),
        pytest.param({"created_at": "2026-12-13T00:00:00Z"}, id="forbidden-created_at"),
        pytest.param({"timezone": "UTC", "user_id": str(uuid.uuid4())}, id="valid-plus-forbidden"),
    ],
)
def test_invalid_updates_are_rejected(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ProfileUpdate.model_validate(body)
