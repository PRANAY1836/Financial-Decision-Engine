"""Request/response models for ``/api/v1/me``.

Money is exchanged as fixed two-decimal strings, never JSON floats.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import NonNegativeInrAmount, format_inr

__all__ = ["ProfileResponse", "ProfileUpdate", "format_inr", "iana_timezones"]

IncomeCertainty = Literal["CONFIRMED_ONLY", "INCLUDE_ESTIMATED"]

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
HorizonDays = Annotated[int, Field(strict=True, ge=1, le=365)]

_NON_NULLABLE = (
    "timezone",
    "safety_buffer_inr",
    "default_horizon_days",
    "default_income_certainty",
)


@lru_cache(maxsize=1)
def iana_timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    display_name: str | None
    timezone: str
    currency_code: Literal["INR"]
    safety_buffer_inr: NonNegativeInrAmount
    default_horizon_days: int
    default_income_certainty: IncomeCertainty
    created_at: UtcDateTime
    updated_at: UtcDateTime


class ProfileUpdate(BaseModel):
    """PATCH body. Unknown fields (user_id, currency_code, deletion_requested_at, ...) -> 422."""

    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    timezone: str | None = Field(default=None, max_length=64)
    safety_buffer_inr: NonNegativeInrAmount | None = None
    default_horizon_days: HorizonDays | None = None
    default_income_certainty: IncomeCertainty | None = None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in iana_timezones():
            raise ValueError("must be a valid IANA timezone such as 'Asia/Kolkata'")
        return value

    @model_validator(mode="after")
    def _validate_presence(self) -> ProfileUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one updatable field is required")
        for name in _NON_NULLABLE:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}
