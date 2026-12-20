"""The service clock (Milestone 5): UTC now and the caller's local date ``d0``.

Tests monkeypatch ``utcnow`` to pin the clock.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    return datetime.now(UTC)


def local_today(timezone: str) -> date:
    """``d0``: today's date in the caller's profile timezone (IANA name)."""
    return utcnow().astimezone(ZoneInfo(timezone)).date()
