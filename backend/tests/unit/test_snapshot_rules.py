"""Snapshot boundary normalisation, future guard, anchor ordering and freshness (no DB)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.errors import AppError
from app.domain.snapshot_rules import classify_freshness, resolve_anchor
from app.services.snapshots import CUTOFF_RANK, ensure_not_in_future, normalize_boundary

KOLKATA = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 12, 10)


def test_cutoff_ranks_are_fixed() -> None:
    assert CUTOFF_RANK == {"START_OF_DAY": 1, "AS_OF_TIMESTAMP": 2, "END_OF_DAY": 3}


def test_start_of_day_is_local_midnight_in_snapshot_timezone() -> None:
    boundary = normalize_boundary(
        snapshot_date=DAY,
        boundary_mode="START_OF_DAY",
        snapshot_time_at=None,
        snapshot_timezone="Asia/Kolkata",
    )
    assert boundary.cutoff_rank == 1
    assert boundary.snapshot_time_at is None
    assert boundary.normalized_effective_at == datetime(2026, 12, 9, 18, 30, tzinfo=UTC)
    assert boundary.normalized_effective_at.astimezone(KOLKATA).time().isoformat() == "00:00:00"


def test_end_of_day_is_last_microsecond_of_the_local_day() -> None:
    boundary = normalize_boundary(
        snapshot_date=DAY,
        boundary_mode="END_OF_DAY",
        snapshot_time_at=None,
        snapshot_timezone="Asia/Kolkata",
    )
    assert boundary.cutoff_rank == 3
    assert boundary.normalized_effective_at == datetime(
        2026, 12, 10, 18, 29, 59, 999999, tzinfo=UTC
    )
    local = boundary.normalized_effective_at.astimezone(KOLKATA)
    assert (local.date(), local.time().isoformat()) == (DAY, "23:59:59.999999")


def test_as_of_timestamp_keeps_the_exact_instant() -> None:
    at = datetime(2026, 12, 10, 12, 15, 30, 250000, tzinfo=KOLKATA)
    boundary = normalize_boundary(
        snapshot_date=DAY,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_time_at=at,
        snapshot_timezone="Asia/Kolkata",
    )
    assert boundary.cutoff_rank == 2
    assert boundary.normalized_effective_at == at
    assert boundary.normalized_effective_at.tzinfo == UTC
    assert boundary.snapshot_time_at == at


@pytest.mark.parametrize(
    "at",
    [
        # 2026-12-09 23:59 local: the day before snapshot_date
        datetime(2026, 12, 9, 18, 29, 59, tzinfo=UTC),
        # 2026-12-11 00:00 local: the day after
        datetime(2026, 12, 10, 18, 30, tzinfo=UTC),
    ],
)
def test_as_of_timestamp_on_another_local_date_is_rejected(at: datetime) -> None:
    with pytest.raises(AppError) as exc:
        normalize_boundary(
            snapshot_date=DAY,
            boundary_mode="AS_OF_TIMESTAMP",
            snapshot_time_at=at,
            snapshot_timezone="Asia/Kolkata",
        )
    assert (exc.value.status_code, exc.value.code) == (422, "SNAPSHOT_DATE_MISMATCH")


def test_local_date_is_judged_in_the_snapshot_timezone_not_utc() -> None:
    # 2026-12-10 02:00 IST is still 2026-12-09 in UTC.
    at = datetime(2026, 12, 9, 20, 30, tzinfo=UTC)
    boundary = normalize_boundary(
        snapshot_date=DAY,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_time_at=at,
        snapshot_timezone="Asia/Kolkata",
    )
    assert boundary.normalized_effective_at == at


def test_day_boundaries_follow_dst_transitions_exactly() -> None:
    # America/New_York springs forward on 2026-03-08 (a 23-hour local day).
    start = normalize_boundary(
        snapshot_date=date(2026, 3, 8),
        boundary_mode="START_OF_DAY",
        snapshot_time_at=None,
        snapshot_timezone="America/New_York",
    ).normalized_effective_at
    end = normalize_boundary(
        snapshot_date=date(2026, 3, 8),
        boundary_mode="END_OF_DAY",
        snapshot_time_at=None,
        snapshot_timezone="America/New_York",
    ).normalized_effective_at
    assert start == datetime(2026, 3, 8, 5, 0, tzinfo=UTC)  # 00:00 EST
    assert end == datetime(2026, 3, 9, 3, 59, 59, 999999, tzinfo=UTC)  # 23:59:59.999999 EDT
    assert end - start == timedelta(hours=23) - timedelta(microseconds=1)


def test_mode_and_time_coupling_is_enforced() -> None:
    with pytest.raises(ValueError, match="does not take snapshot_time_at"):
        normalize_boundary(
            snapshot_date=DAY,
            boundary_mode="END_OF_DAY",
            snapshot_time_at=datetime(2026, 12, 10, 6, tzinfo=UTC),
            snapshot_timezone="Asia/Kolkata",
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        normalize_boundary(
            snapshot_date=DAY,
            boundary_mode="AS_OF_TIMESTAMP",
            snapshot_time_at=None,
            snapshot_timezone="Asia/Kolkata",
        )


NOW = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "offset",
    [timedelta(0), timedelta(seconds=5), -timedelta(days=400)],
    ids=["now", "exactly-5s-ahead", "past"],
)
def test_boundaries_up_to_five_seconds_ahead_are_accepted(offset: timedelta) -> None:
    ensure_not_in_future(NOW + offset, NOW)


@pytest.mark.parametrize(
    "offset",
    [timedelta(seconds=5, microseconds=1), timedelta(minutes=1), timedelta(days=1)],
    ids=["5s-plus-1us", "1-minute", "1-day"],
)
def test_boundaries_more_than_five_seconds_ahead_are_rejected(offset: timedelta) -> None:
    with pytest.raises(AppError) as exc:
        ensure_not_in_future(NOW + offset, NOW)
    assert (exc.value.status_code, exc.value.code) == (422, "SNAPSHOT_BOUNDARY_IN_FUTURE")


@pytest.mark.parametrize(
    ("age", "status", "age_days"),
    [
        (timedelta(0), "FRESH", 0),
        (timedelta(days=6), "FRESH", 6),
        (timedelta(days=7) - timedelta(microseconds=1), "FRESH", 6),
        (timedelta(days=7), "WARNING", 7),
        (timedelta(days=29, hours=23), "WARNING", 29),
        (timedelta(days=30), "CRITICAL", 30),
        (timedelta(days=400), "CRITICAL", 400),
    ],
)
def test_freshness_thresholds(age: timedelta, status: str, age_days: int) -> None:
    freshness = classify_freshness(NOW - age, NOW)
    assert (freshness.status, freshness.age_days) == (status, age_days)


def test_no_snapshot_is_missing() -> None:
    freshness = classify_freshness(None, NOW)
    assert (freshness.status, freshness.age_days) == ("MISSING", None)


@dataclass(frozen=True)
class Candidate:
    name: str
    normalized_effective_at: datetime
    cutoff_rank: int
    created_at: datetime
    id: uuid.UUID


def _candidate(
    name: str,
    effective_at: datetime,
    rank: int,
    created_offset_s: int = 0,
    id_: uuid.UUID | None = None,
) -> Candidate:
    return Candidate(
        name,
        effective_at,
        rank,
        NOW + timedelta(seconds=created_offset_s),
        id_ or uuid.uuid4(),
    )


def _boundary(mode: str, at: datetime | None = None) -> datetime:
    return normalize_boundary(
        snapshot_date=DAY,
        boundary_mode=mode,  # type: ignore[arg-type]
        snapshot_time_at=at,
        snapshot_timezone="Asia/Kolkata",
    ).normalized_effective_at


def test_anchor_prefers_the_latest_boundary_on_the_same_local_date() -> None:
    start = _candidate("start", _boundary("START_OF_DAY"), 1, created_offset_s=30)
    noon = _candidate(
        "noon", _boundary("AS_OF_TIMESTAMP", datetime(2026, 12, 10, 12, tzinfo=KOLKATA)), 2, 20
    )
    end = _candidate("end", _boundary("END_OF_DAY"), 3, created_offset_s=0)
    assert resolve_anchor([start, noon, end], NOW) is end
    # Before the end of the day only the earlier boundaries are eligible.
    assert resolve_anchor([start, noon, end], datetime(2026, 12, 10, 13, tzinfo=KOLKATA)) is noon
    assert resolve_anchor([start, noon, end], datetime(2026, 12, 10, 1, tzinfo=KOLKATA)) is start
    assert resolve_anchor([start, noon, end], datetime(2026, 12, 9, 23, tzinfo=KOLKATA)) is None


def test_cutoff_rank_breaks_ties_on_the_same_instant() -> None:
    midnight = datetime(2026, 12, 10, 0, 0, tzinfo=KOLKATA)
    start = _candidate("start", _boundary("START_OF_DAY"), 1, created_offset_s=10)
    as_of_midnight = _candidate("as-of", _boundary("AS_OF_TIMESTAMP", midnight), 2, 0)
    assert start.normalized_effective_at == as_of_midnight.normalized_effective_at
    assert resolve_anchor([start, as_of_midnight], NOW) is as_of_midnight

    last_us = datetime(2026, 12, 10, 23, 59, 59, 999999, tzinfo=KOLKATA)
    end = _candidate("end", _boundary("END_OF_DAY"), 3, created_offset_s=0)
    as_of_last = _candidate("as-of-last", _boundary("AS_OF_TIMESTAMP", last_us), 2, 10)
    assert end.normalized_effective_at == as_of_last.normalized_effective_at
    assert resolve_anchor([as_of_last, end], NOW) is end


def test_created_at_then_id_break_remaining_ties() -> None:
    effective = _boundary("END_OF_DAY")
    older = _candidate("older", effective, 3, created_offset_s=0)
    newer = _candidate("newer", effective, 3, created_offset_s=1)
    assert resolve_anchor([newer, older], NOW) is newer

    low = _candidate("low", effective, 3, 5, uuid.UUID(int=1))
    high = _candidate("high", effective, 3, 5, uuid.UUID(int=2))
    assert resolve_anchor([high, low], NOW) is high
