"""Shared response field types."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC)


# Every API timestamp is rendered in UTC ("...Z"), whatever the DB session timezone is.
UtcDateTime = Annotated[datetime, AfterValidator(_to_utc)]
