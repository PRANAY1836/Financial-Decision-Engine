"""ADR-0005 recurrence: anchor-relative month-end clamping, windows and end dates (pure)."""

from __future__ import annotations

from datetime import date

import pytest

from app.domain.recurrence import (
    MATERIALIZATION_HORIZON_DAYS,
    add_months_clamped,
    materialization_window,
    nth_occurrence,
    occurrence_dates,
)

WIDE = {"window_start": date(2000, 1, 1), "window_end": date(2100, 12, 31)}


def dates(*isos: str) -> list[date]:
    return [date.fromisoformat(d) for d in isos]


def test_monthly_from_jan_31_clamps_without_drifting() -> None:
    result = occurrence_dates(
        "MONTHLY", date(2026, 1, 31), window_start=date(2026, 1, 1), window_end=date(2026, 5, 31)
    )
    assert result == dates("2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31")


def test_monthly_from_jan_31_in_a_leap_year() -> None:
    result = occurrence_dates(
        "MONTHLY", date(2028, 1, 31), window_start=date(2028, 1, 1), window_end=date(2028, 3, 31)
    )
    assert result == dates("2028-01-31", "2028-02-29", "2028-03-31")


def test_monthly_from_the_30th_and_29th() -> None:
    assert nth_occurrence("MONTHLY", date(2026, 1, 30), 1) == date(2026, 2, 28)
    assert nth_occurrence("MONTHLY", date(2026, 1, 30), 2) == date(2026, 3, 30)
    assert nth_occurrence("MONTHLY", date(2026, 1, 29), 1) == date(2026, 2, 28)
    assert nth_occurrence("MONTHLY", date(2026, 1, 15), 13) == date(2027, 2, 15)


def test_quarterly_clamps_relative_to_the_anchor() -> None:
    result = occurrence_dates(
        "QUARTERLY",
        date(2025, 11, 30),
        window_start=date(2025, 1, 1),
        window_end=date(2026, 12, 31),
    )
    assert result == dates("2025-11-30", "2026-02-28", "2026-05-30", "2026-08-30", "2026-11-30")


def test_quarterly_from_month_end() -> None:
    result = occurrence_dates(
        "QUARTERLY", date(2026, 3, 31), window_start=date(2026, 1, 1), window_end=date(2027, 3, 31)
    )
    assert result == dates("2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31", "2027-03-31")


def test_yearly_leap_day() -> None:
    result = occurrence_dates(
        "YEARLY", date(2024, 2, 29), window_start=date(2024, 1, 1), window_end=date(2028, 12, 31)
    )
    assert result == dates("2024-02-29", "2025-02-28", "2026-02-28", "2027-02-28", "2028-02-29")


def test_weekly_and_biweekly() -> None:
    weekly = occurrence_dates(
        "WEEKLY", date(2026, 3, 1), window_start=date(2026, 3, 1), window_end=date(2026, 3, 29)
    )
    assert weekly == dates("2026-03-01", "2026-03-08", "2026-03-15", "2026-03-22", "2026-03-29")
    biweekly = occurrence_dates(
        "BIWEEKLY", date(2026, 3, 1), window_start=date(2026, 3, 1), window_end=date(2026, 4, 12)
    )
    assert biweekly == dates("2026-03-01", "2026-03-15", "2026-03-29", "2026-04-12")


def test_end_date_caps_the_series_inclusively() -> None:
    result = occurrence_dates("MONTHLY", date(2026, 1, 31), end_date=date(2026, 3, 31), **WIDE)
    assert result == dates("2026-01-31", "2026-02-28", "2026-03-31")
    assert occurrence_dates("MONTHLY", date(2026, 1, 31), end_date=date(2026, 3, 30), **WIDE)[
        -1
    ] == date(2026, 2, 28)
    assert occurrence_dates("WEEKLY", date(2026, 1, 1), end_date=date(2026, 1, 1), **WIDE) == [
        date(2026, 1, 1)
    ]


@pytest.mark.parametrize("cadence", ["WEEKLY", "BIWEEKLY", "MONTHLY", "QUARTERLY", "YEARLY"])
def test_window_start_mid_series_equals_filtering_the_full_series(cadence: str) -> None:
    anchor = date(2024, 1, 31)
    full = occurrence_dates(cadence, anchor, window_start=anchor, window_end=date(2030, 12, 31))
    for start in (date(2024, 2, 29), date(2025, 3, 1), date(2026, 12, 31), date(2029, 2, 28)):
        windowed = occurrence_dates(
            cadence, anchor, window_start=start, window_end=date(2030, 12, 31)
        )
        assert windowed == [d for d in full if d >= start], (cadence, start)


def test_empty_windows() -> None:
    assert (
        occurrence_dates(
            "MONTHLY", date(2026, 5, 1), window_start=date(2026, 1, 1), window_end=date(2026, 4, 30)
        )
        == []
    )
    assert (
        occurrence_dates(
            "MONTHLY",
            date(2026, 1, 1),
            end_date=date(2026, 2, 1),
            window_start=date(2026, 3, 1),
            window_end=date(2026, 12, 31),
        )
        == []
    )


def test_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="cadence"):
        occurrence_dates("DAILY", date(2026, 1, 1), **WIDE)
    with pytest.raises(ValueError, match="end_date"):
        occurrence_dates("MONTHLY", date(2026, 1, 2), end_date=date(2026, 1, 1), **WIDE)
    with pytest.raises(ValueError, match="n must be"):
        nth_occurrence("MONTHLY", date(2026, 1, 1), -1)


def test_add_months_across_years() -> None:
    assert add_months_clamped(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert add_months_clamped(date(2026, 12, 31), 2) == date(2027, 2, 28)
    assert add_months_clamped(date(2026, 1, 31), 24) == date(2028, 1, 31)


def test_materialization_window() -> None:
    today = date(2026, 3, 15)
    assert MATERIALIZATION_HORIZON_DAYS == 372
    assert materialization_window(date(2020, 1, 1), today) == (date(2026, 2, 12), date(2027, 3, 22))
    assert materialization_window(date(2026, 3, 1), today) == (date(2026, 3, 1), date(2027, 3, 22))
    assert materialization_window(date(2026, 9, 1), today) == (date(2026, 9, 1), date(2027, 3, 22))
