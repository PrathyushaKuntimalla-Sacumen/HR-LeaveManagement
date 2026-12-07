"""Filter rules for the leave-request list.

Kept out of the router so the filters can be tested as pure predicates against
a session, without HTTP, and so the query-building stays readable.

Two decisions worth stating:

* ``from_date``/``to_date`` filter on **overlap**, not containment. Asking for
  "leave in March" should return a request that starts in February and ends in
  March; containment would hide it.
* An out-of-range ``status`` is rejected in the interface layer by the enum, so
  this module only ever sees valid values.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import Select

from app.models import LeaveRequest


def apply_filters(
    query: Select[tuple[LeaveRequest]],
    *,
    statuses: frozenset[str] | None = None,
    leave_type_id: int | None = None,
    employee_id: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> Select[tuple[LeaveRequest]]:
    """Narrow ``query`` by the supplied filters.

    Every filter is optional; an omitted one leaves the query untouched. When
    both dates are supplied the router has already rejected ``to_date <
    from_date``.
    """
    if statuses:
        query = query.where(LeaveRequest.status.in_(sorted(statuses)))
    if leave_type_id is not None:
        query = query.where(LeaveRequest.leave_type_id == leave_type_id)
    if employee_id is not None:
        query = query.where(LeaveRequest.employee_id == employee_id)
    if from_date is not None:
        # Overlap: the request ends on or after the window starts.
        query = query.where(LeaveRequest.end_date >= from_date)
    if to_date is not None:
        # Overlap: the request starts on or before the window ends.
        query = query.where(LeaveRequest.start_date <= to_date)
    return query
