"""Working-day calculation.

Weekends and configured holidays are not counted, and the result is bucketed by
calendar year so a request that crosses New Year is validated against -- and
later deducted from -- each year's balance separately.

The calculation is deliberately pure: it takes the holiday dates as a set
rather than a session, so it can be tested exhaustively without a database.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

#: ``date.weekday()`` values for Saturday and Sunday.
_WEEKEND = frozenset({5, 6})


def count_working_days(
    start_date: date,
    end_date: date,
    holidays: frozenset[date] | set[date],
) -> dict[int, int]:
    """Working days between two dates, grouped by calendar year.

    Both ends are inclusive. Years with no working days are omitted entirely,
    so a caller never has to filter zero-valued buckets out.

    Raises ``ValueError`` if ``end_date`` precedes ``start_date``. The schema
    and the database both reject that case; this guard keeps the helper honest
    if it is ever called directly.
    """
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")

    counts: dict[int, int] = defaultdict(int)
    current = start_date
    one_day = timedelta(days=1)
    while current <= end_date:
        if current.weekday() not in _WEEKEND and current not in holidays:
            counts[current.year] += 1
        current += one_day

    # Sorted so the breakdown is deterministic; dict order is otherwise the
    # order in which the years were first encountered.
    return dict(sorted(counts.items()))
