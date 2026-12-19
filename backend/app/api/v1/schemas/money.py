"""Shared INR money types for request/response models.

Money is stored as ``NUMERIC(14,2)`` and exchanged as fixed two-decimal
strings such as ``"12500.50"``. JSON floats are rejected on input (they cannot
represent paise exactly) and never produced on output.

* Input: a decimal string (``"12500.5"``, ``"-250"``) or a JSON integer.
  Exponents, NaN, Infinity, floats, booleans, more than 2 decimal places and
  values outside ``NUMERIC(14,2)`` are rejected with 422.
* Output: ``format_inr`` always renders exactly two decimals (``"0.00"``,
  never ``"-0.00"``).
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BeforeValidator, Field, PlainSerializer, WithJsonSchema

TWO_PLACES = Decimal("0.01")
MAX_INR = Decimal("999999999999.99")  # NUMERIC(14,2)
INR_STRING_PATTERN = r"^-?\d{1,12}\.\d{2}$"

_PLAIN_DECIMAL = re.compile(r"^-?\d+(?:\.\d+)?$")


def format_inr(value: Decimal) -> str:
    """Exactly two decimals; ``-0.00`` is normalised to ``0.00``."""
    quantized = value.quantize(TWO_PLACES)
    if quantized.is_zero():
        quantized = abs(quantized)
    return f"{quantized:.2f}"


def _parse_inr(value: Any) -> Any:
    if isinstance(value, bool | float):
        raise ValueError('must be a decimal string such as "1500.00", not a JSON number')
    if isinstance(value, str):
        text = value.strip()
        if not _PLAIN_DECIMAL.fullmatch(text):
            raise ValueError('must be a plain decimal string such as "1500.00"')
        return Decimal(text)
    return value


_INR_FIELD = Field(max_digits=14, decimal_places=2, allow_inf_nan=False)
_INR_INPUT_SCHEMA = WithJsonSchema(
    {"type": "string", "pattern": r"^-?\d{1,12}(\.\d{1,2})?$", "examples": ["12500.50"]},
    mode="validation",
)
_INR_OUTPUT = PlainSerializer(format_inr, return_type=str, when_used="always")
_INR_OUTPUT_SCHEMA = WithJsonSchema(
    {"type": "string", "pattern": INR_STRING_PATTERN, "examples": ["12500.50"]},
    mode="serialization",
)

# Signed amount (e.g. an overdrawn current-account balance).
InrAmount = Annotated[
    Decimal,
    BeforeValidator(_parse_inr),
    Field(ge=-MAX_INR, le=MAX_INR),
    _INR_FIELD,
    _INR_INPUT_SCHEMA,
    _INR_OUTPUT,
    _INR_OUTPUT_SCHEMA,
]

# Strictly positive amount (a transaction or transfer: direction carries the sign).
PositiveInrAmount = Annotated[
    Decimal,
    BeforeValidator(_parse_inr),
    Field(gt=0, le=MAX_INR),
    _INR_FIELD,
    _INR_INPUT_SCHEMA,
    _INR_OUTPUT,
    _INR_OUTPUT_SCHEMA,
]

# Amount that can never be negative (e.g. the profile's safety buffer).
NonNegativeInrAmount = Annotated[
    Decimal,
    BeforeValidator(_parse_inr),
    Field(ge=0, le=MAX_INR),
    _INR_FIELD,
    _INR_INPUT_SCHEMA,
    _INR_OUTPUT,
    _INR_OUTPUT_SCHEMA,
]
