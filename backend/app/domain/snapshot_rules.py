"""Pure snapshot rules shared by the snapshot service and the cash-flow engine.

Moved here from ``app.services.snapshots`` in Milestone 7 so that the pure
engine (``app.domain.cashflow``) can use them without importing the database
layer; ``app.services.snapshots`` re-exports every name unchanged.

ADR-0001 (anchor)
    The anchor for an instant is the latest snapshot with
    ``normalized_effective_at <= as_of``, ordered by
    ``(normalized_effective_at, cutoff_rank, created_at, id)`` descending.

ADR-0005 (freshness)
    Age of the anchor: ``< 7 days`` FRESH, ``< 30 days`` WARNING, otherwise
    CRITICAL; no anchor at all is MISSING.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import UUID

FreshnessStatus = Literal["FRESH", "WARNING", "CRITICAL", "MISSING"]

WARNING_AGE = timedelta(days=7)
CRITICAL_AGE = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class Freshness:
    status: FreshnessStatus
    age_days: int | None


def classify_freshness(effective_at: datetime | None, as_of: datetime) -> Freshness:
    if effective_at is None:
        return Freshness("MISSING", None)
    age = max(as_of - effective_at, timedelta(0))
    if age < WARNING_AGE:
        status: FreshnessStatus = "FRESH"
    elif age < CRITICAL_AGE:
        status = "WARNING"
    else:
        status = "CRITICAL"
    return Freshness(status, age.days)


class AnchorCandidate(Protocol):
    @property
    def normalized_effective_at(self) -> datetime: ...
    @property
    def cutoff_rank(self) -> int: ...
    @property
    def created_at(self) -> datetime: ...
    @property
    def id(self) -> UUID: ...


def anchor_sort_key(snapshot: AnchorCandidate) -> tuple[datetime, int, datetime, UUID]:
    return (
        snapshot.normalized_effective_at,
        snapshot.cutoff_rank,
        snapshot.created_at,
        snapshot.id,
    )


def resolve_anchor[T: AnchorCandidate](candidates: Iterable[T], as_of: datetime) -> T | None:
    """Pure-Python twin of the SQL anchor query."""
    eligible = [s for s in candidates if s.normalized_effective_at <= as_of]
    return max(eligible, key=anchor_sort_key, default=None)
