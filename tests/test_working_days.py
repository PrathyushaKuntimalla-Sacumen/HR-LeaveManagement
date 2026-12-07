"""Stage 5: working-day calculation.

Pure-function tests: no database, no client. The canonical cross-year example
from the brief is pinned here, because it is the one case both the plan and the
human corrected.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.services.working_days import count_working_days


def _days(*args: tuple[int, int, int]) -> frozenset[date]:
    return frozenset(date(*arg) for arg in args)


def test_a_full_week_counts_five_days() -> None:
    # 2026-03-09 is a Monday.
    assert count_working_days(date(2026, 3, 9), date(2026, 3, 13), frozenset()) == {
        2026: 5
    }


def test_weekends_are_not_counted() -> None:
    # Monday to the following Sunday: five working days, two weekend days.
    assert count_working_days(date(2026, 3, 9), date(2026, 3, 15), frozenset()) == {
        2026: 5
    }


def test_a_weekend_only_range_counts_nothing() -> None:
    # 2026-03-14 is a Saturday, 2026-03-15 a Sunday.
    assert count_working_days(date(2026, 3, 14), date(2026, 3, 15), frozenset()) == {}


def test_a_holiday_on_a_weekday_is_not_counted() -> None:
    holidays = _days((2026, 3, 11))  # Wednesday
    assert count_working_days(date(2026, 3, 9), date(2026, 3, 13), holidays) == {
        2026: 4
    }


def test_a_holiday_on_a_weekend_changes_nothing() -> None:
    holidays = _days((2026, 3, 14))  # Saturday
    assert count_working_days(date(2026, 3, 9), date(2026, 3, 15), holidays) == {
        2026: 5
    }


def test_a_single_working_day_is_inclusive_of_both_ends() -> None:
    assert count_working_days(date(2026, 3, 9), date(2026, 3, 9), frozenset()) == {
        2026: 1
    }


def test_friday_to_monday_with_monday_a_holiday_counts_one_day() -> None:
    """The demo scenario: only the Friday is working."""
    holidays = _days((2026, 3, 16))  # Monday
    assert count_working_days(date(2026, 3, 13), date(2026, 3, 16), holidays) == {
        2026: 1
    }


def test_cross_year_range_is_split_per_calendar_year() -> None:
    """The canonical example, verified independently.

    2026-12-31 is a Thursday, 2027-01-01 a Friday holiday, 2027-01-04 a Monday,
    2027-01-05 a Tuesday. That is 1 day in 2026 and 2 in 2027 -- not 1 + 3.
    """
    holidays = _days((2027, 1, 1))
    breakdown = count_working_days(date(2026, 12, 31), date(2027, 1, 5), holidays)

    assert breakdown == {2026: 1, 2027: 2}
    assert sum(breakdown.values()) == 3


def test_cross_year_without_the_holiday_adds_a_day() -> None:
    breakdown = count_working_days(date(2026, 12, 31), date(2027, 1, 5), frozenset())
    assert breakdown == {2026: 1, 2027: 3}


def test_years_are_returned_in_ascending_order() -> None:
    breakdown = count_working_days(
        date(2025, 12, 29), date(2026, 1, 9), frozenset()
    )
    assert list(breakdown) == [2025, 2026]


def test_a_year_with_no_working_days_is_omitted() -> None:
    # Saturday 2026-12-26 to Friday 2027-01-01, with the 1st a holiday: only
    # 2026 contributes. 2027 must not appear with a zero.
    holidays = _days((2027, 1, 1))
    breakdown = count_working_days(date(2026, 12, 26), date(2027, 1, 1), holidays)
    assert 2027 not in breakdown
    assert breakdown == {2026: 4}


def test_reversed_dates_raise() -> None:
    with pytest.raises(ValueError):
        count_working_days(date(2026, 3, 10), date(2026, 3, 9), frozenset())
