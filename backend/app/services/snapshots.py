"""Balance snapshots: boundary normalisation, future guard, anchors and freshness.

ADR-0001 (boundaries)
    ``cutoff_rank`` and ``normalized_effective_at`` are derived
    deterministically from ``(snapshot_date, boundary_mode, snapshot_time_at,
    snapshot_timezone)``:

    * ``START_OF_DAY`` (rank 1): the first instant of ``snapshot_date`` in
      ``snapshot_timezone`` (local 00:00:00).
    * ``AS_OF_TIMESTAMP`` (rank 2): exactly ``snapshot_time_at``. Its local date
      in ``snapshot_timezone`` must equal ``snapshot_date``.
    * ``END_OF_DAY`` (rank 3): the last microsecond of ``snapshot_date`` in
      ``snapshot_timezone`` (local 23:59:59.999999), computed as the start of
      the next local day minus 1 µs so DST transitions are handled exactly.

    A boundary more than 5 seconds in the future is rejected here *and* by the
    database trigger ``app.trg_reject_future_snapshot_boundary`` (SQLSTATE
    ``FDE01``); both surface as ``422 SNAPSHOT_BOUNDARY_IN_FUTURE``.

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
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import SNAPSHOT_BOUNDARY_IN_FUTURE_SQLSTATE, sqlstate
from app.models.balance_snapshot import BalanceSnapshot
from app.repositories.accounts import AccountRepository
from app.repositories.balance_snapshots import BalanceSnapshotRepository
from app.services.errors import not_found

BoundaryMode = Literal["START_OF_DAY", "AS_OF_TIMESTAMP", "END_OF_DAY"]
BalanceBasis = Literal["AVAILABLE", "LEDGER"]
FreshnessStatus = Literal["FRESH", "WARNING", "CRITICAL", "MISSING"]

CUTOFF_RANK: dict[str, int] = {"START_OF_DAY": 1, "AS_OF_TIMESTAMP": 2, "END_OF_DAY": 3}
FUTURE_TOLERANCE = timedelta(seconds=5)
WARNING_AGE = timedelta(days=7)
CRITICAL_AGE = timedelta(days=30)
ONE_MICROSECOND = timedelta(microseconds=1)

SNAPSHOT_BOUNDARY_IN_FUTURE = "SNAPSHOT_BOUNDARY_IN_FUTURE"
SNAPSHOT_DATE_MISMATCH = "SNAPSHOT_DATE_MISMATCH"
ACCOUNT_ARCHIVED = "ACCOUNT_ARCHIVED"


def utcnow() -> datetime:
    """Current instant (UTC). Tests monkeypatch this to pin the clock."""
    return datetime.now(UTC)


def snapshot_boundary_in_future() -> AppError:
    return AppError(
        status_code=422,
        code=SNAPSHOT_BOUNDARY_IN_FUTURE,
        message="The snapshot boundary is more than 5 seconds in the future.",
    )


def snapshot_date_mismatch() -> AppError:
    return AppError(
        status_code=422,
        code=SNAPSHOT_DATE_MISMATCH,
        message="snapshot_time_at does not fall on snapshot_date in snapshot_timezone.",
    )


def account_archived() -> AppError:
    return AppError(
        status_code=409,
        code=ACCOUNT_ARCHIVED,
        message="Snapshots cannot be recorded for an archived account.",
    )


@dataclass(frozen=True, slots=True)
class SnapshotBoundary:
    boundary_mode: BoundaryMode
    cutoff_rank: int
    snapshot_date: date
    snapshot_time_at: datetime | None
    snapshot_timezone: str
    normalized_effective_at: datetime


def _local_day_start(day: date, zone: ZoneInfo) -> datetime:
    # fold=0: in a midnight DST gap this resolves to the first real instant of
    # the day; in a midnight overlap it picks the earlier occurrence.
    return datetime.combine(day, time(0, 0), tzinfo=zone).astimezone(UTC)


def normalize_boundary(
    *,
    snapshot_date: date,
    boundary_mode: BoundaryMode,
    snapshot_time_at: datetime | None,
    snapshot_timezone: str,
) -> SnapshotBoundary:
    """Deterministic (rank, effective instant) for a snapshot; raises AppError on mismatch."""
    zone = ZoneInfo(snapshot_timezone)
    if boundary_mode == "AS_OF_TIMESTAMP":
        if snapshot_time_at is None or snapshot_time_at.tzinfo is None:
            raise ValueError("AS_OF_TIMESTAMP needs a timezone-aware snapshot_time_at")
        effective_at = snapshot_time_at.astimezone(UTC)
        if effective_at.astimezone(zone).date() != snapshot_date:
            raise snapshot_date_mismatch()
        time_at: datetime | None = effective_at
    else:
        if snapshot_time_at is not None:
            raise ValueError(f"{boundary_mode} does not take snapshot_time_at")
        if boundary_mode == "START_OF_DAY":
            effective_at = _local_day_start(snapshot_date, zone)
        else:
            effective_at = _local_day_start(snapshot_date + timedelta(days=1), zone)
            effective_at -= ONE_MICROSECOND
        time_at = None
    return SnapshotBoundary(
        boundary_mode=boundary_mode,
        cutoff_rank=CUTOFF_RANK[boundary_mode],
        snapshot_date=snapshot_date,
        snapshot_time_at=time_at,
        snapshot_timezone=snapshot_timezone,
        normalized_effective_at=effective_at,
    )


def ensure_not_in_future(effective_at: datetime, now: datetime) -> None:
    if effective_at > now + FUTURE_TOLERANCE:
        raise snapshot_boundary_in_future()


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
    """Pure-Python twin of the SQL anchor query (used by unit tests and docs)."""
    eligible = [s for s in candidates if s.normalized_effective_at <= as_of]
    return max(eligible, key=anchor_sort_key, default=None)


@dataclass(frozen=True, slots=True)
class NewSnapshot:
    balance_inr: Decimal
    balance_basis: BalanceBasis
    boundary_mode: BoundaryMode
    snapshot_date: date
    snapshot_time_at: datetime | None
    snapshot_timezone: str | None
    note: str | None


class SnapshotService:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._snapshots = BalanceSnapshotRepository(session)

    def record(
        self, user_id: UUID, account_id: UUID, data: NewSnapshot, *, default_timezone: str
    ) -> BalanceSnapshot:
        account = self._accounts.get(user_id, account_id, lock=True)
        if account is None:
            raise not_found("Account")
        if account.is_archived:
            raise account_archived()

        boundary = normalize_boundary(
            snapshot_date=data.snapshot_date,
            boundary_mode=data.boundary_mode,
            snapshot_time_at=data.snapshot_time_at,
            snapshot_timezone=data.snapshot_timezone or default_timezone,
        )
        ensure_not_in_future(boundary.normalized_effective_at, utcnow())

        values = {
            "balance_inr": data.balance_inr,
            "balance_basis": data.balance_basis,
            "boundary_mode": boundary.boundary_mode,
            "cutoff_rank": boundary.cutoff_rank,
            "snapshot_date": boundary.snapshot_date,
            "snapshot_time_at": boundary.snapshot_time_at,
            "snapshot_timezone": boundary.snapshot_timezone,
            "normalized_effective_at": boundary.normalized_effective_at,
            "note": data.note,
        }
        try:
            return self._snapshots.create(user_id, account_id, values)
        except DBAPIError as exc:
            # Write-time guard in PostgreSQL (clock skew or a stale app clock).
            if sqlstate(exc) == SNAPSHOT_BOUNDARY_IN_FUTURE_SQLSTATE:
                raise snapshot_boundary_in_future() from None
            raise

    def list_for_account(
        self, user_id: UUID, account_id: UUID, *, limit: int
    ) -> list[BalanceSnapshot]:
        if self._accounts.get(user_id, account_id) is None:
            raise not_found("Account")
        return self._snapshots.list_for_account(user_id, account_id, limit=limit)
