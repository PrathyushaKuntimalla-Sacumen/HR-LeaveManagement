"""Leave-request rules: creation, editing, and the decision workflow.

Before a request is decided (Stage 5):

* the employee needs a manager (they cannot file otherwise),
* the range must contain at least one working day,
* it must not overlap the same employee's PENDING or APPROVED leave,
* every calendar year it touches must have enough balance.

The decision workflow (Stage 6):

* ``PENDING -> APPROVED | REJECTED | CANCELLED`` and nothing else,
* cancellation only before the start date,
* approval deducts the per-year working days from the balance.

Balances are *not* deducted at creation. The requirement is "deducted on
approval", so creation only checks that the days exist; approval repeats the
check atomically because another request may have consumed them in between.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.deps import is_direct_manager
from app.enums import LeaveStatus
from app.errors import ConflictError, ForbiddenError, UnprocessableError
from app.models import (
    Employee,
    Holiday,
    LeaveBalance,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
    utcnow,
)
from app.services.working_days import count_working_days

#: Statuses that occupy an employee's calendar. A REJECTED or CANCELLED request
#: no longer blocks a new one, which is what makes re-filing possible.
_BLOCKING_STATUSES = (LeaveStatus.PENDING.value, LeaveStatus.APPROVED.value)


def holiday_dates(db: Session) -> frozenset[date]:
    """Every configured holiday, as a set for the working-day scan."""
    return frozenset(db.scalars(select(Holiday.date)))


def ensure_has_manager(employee: Employee) -> None:
    """An employee with no manager cannot file: there is nobody to decide."""
    if employee.manager_id is None:
        raise UnprocessableError(
            "You have no manager assigned, so you cannot file a leave request. "
            "Ask HR to assign one.",
            code="NO_MANAGER_ASSIGNED",
        )


def ensure_no_overlap(
    db: Session,
    *,
    employee_id: int,
    start_date: date,
    end_date: date,
    exclude_request_id: int | None = None,
) -> None:
    """Refuse a range intersecting the employee's own pending/approved leave.

    Overlap is calendar-based, not working-day-based: two ranges that share
    only a weekend still conflict. That is the conservative reading of "no
    overlap" and avoids a request whose working days are disjoint but whose
    dates interleave.

    ``exclude_request_id`` lets a PATCH ignore the request being edited; without
    it, changing only the reason would conflict with itself.
    """
    query = select(LeaveRequest).where(
        LeaveRequest.employee_id == employee_id,
        LeaveRequest.status.in_(_BLOCKING_STATUSES),
        LeaveRequest.start_date <= end_date,
        LeaveRequest.end_date >= start_date,
    )
    if exclude_request_id is not None:
        query = query.where(LeaveRequest.id != exclude_request_id)

    conflict = db.scalars(query.order_by(LeaveRequest.start_date).limit(1)).first()
    if conflict is not None:
        raise ConflictError(
            "The requested leave overlaps an existing "
            f"{conflict.status} request ({conflict.start_date} to "
            f"{conflict.end_date}).",
            code="LEAVE_OVERLAP",
        )


def working_day_breakdown(
    db: Session, start_date: date, end_date: date
) -> dict[int, int]:
    """Working days for the range, per calendar year.

    Raises ``422`` when the range contains none: a weekend-only request would
    otherwise create a zero-day record that the ``total_working_days > 0``
    database constraint would reject as a 500.
    """
    breakdown = count_working_days(start_date, end_date, holiday_dates(db))
    if not breakdown:
        raise UnprocessableError(
            "The selected dates contain no working days: weekends and holidays "
            "are not counted as leave.",
            code="NO_WORKING_DAYS",
        )
    return breakdown


def ensure_balance_available(
    db: Session,
    *,
    employee_id: int,
    leave_type: LeaveType,
    breakdown: dict[int, int],
) -> None:
    """Check each year has room for its share of the request.

    A stored ``leave_balances`` row wins; when none exists the leave type's
    current allowance applies with nothing used, matching the read endpoint's
    fallback. Nothing is written -- the row is created at approval.
    """
    for year, days in breakdown.items():
        stored = db.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee_id,
                LeaveBalance.leave_type_id == leave_type.id,
                LeaveBalance.year == year,
            )
        )
        allowance = stored.allowance if stored is not None else leave_type.yearly_allowance
        used = stored.used_days if stored is not None else 0
        remaining = allowance - used
        if days > remaining:
            raise ConflictError(
                f"Insufficient {leave_type.name} balance for {year}: "
                f"requested {days} working day(s), {remaining} remaining "
                f"of {allowance}.",
                code="INSUFFICIENT_BALANCE",
            )


def ensure_decidable(request: LeaveRequest) -> None:
    """Only a PENDING request can move to a decided state.

    This is the message-producing check. The concurrency gate is the conditional
    ``UPDATE`` in ``transition`` below: between this check and the write another
    caller could decide the same request, so the update -- not this function --
    is what makes a double decision impossible.
    """
    if request.status != LeaveStatus.PENDING.value:
        raise ConflictError(
            f"Only a PENDING request can be decided; this one is {request.status}.",
            code="NOT_PENDING",
        )


def ensure_cancellable(request: LeaveRequest, today: date) -> None:
    """A request may be cancelled only while it is PENDING and not yet started."""
    ensure_decidable(request)
    if request.start_date <= today:
        raise ConflictError(
            "A request can only be cancelled before its start date. This one "
            f"starts on {request.start_date}.",
            code="CANNOT_CANCEL_STARTED",
        )


def ensure_may_decide(db: Session, actor: Employee, request: LeaveRequest) -> None:
    """Only the employee's direct manager may approve or reject.

    The relationship comes from ``is_direct_manager``, not the ``manager`` role:
    HR is not a fallback approver, and a manager cannot decide their own
    request. A 403 here is safe to return because the caller can already see the
    request through the scope check that precedes it.
    """
    employee = db.get(Employee, request.employee_id)
    if employee is None or not is_direct_manager(actor, employee):
        raise ForbiddenError(
            "Only this employee's direct manager may decide their request.",
            code="FORBIDDEN",
        )


def transition(
    db: Session,
    *,
    request_id: int,
    new_status: LeaveStatus,
    decided_by: int,
    not_before: date | None = None,
) -> bool:
    """Move a PENDING request to ``new_status``; return whether this call won.

    The conditional ``UPDATE ... WHERE status='PENDING'`` is the concurrency
    gate: two simultaneous approvals both pass ``ensure_decidable`` if it were
    the only check, but only one UPDATE matches a row. The loser gets zero rows
    back and returns False, so it never reaches the balance deduction.

    ``not_before`` adds a second condition to the same statement, so
    cancellation's "before the start date" rule is enforced atomically too, not
    just by the preceding read.

    The row is updated with SQL rather than by mutating the ORM object, so the
    statement itself carries the status condition and cannot be optimised away.
    """
    conditions = [
        LeaveRequest.id == request_id,
        LeaveRequest.status == LeaveStatus.PENDING.value,
    ]
    if not_before is not None:
        conditions.append(LeaveRequest.start_date > not_before)

    result = db.execute(
        update(LeaveRequest)
        .where(*conditions)
        .values(
            status=new_status.value,
            decided_by=decided_by,
            decided_at=utcnow(),
            updated_at=utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def deduct_balance(
    db: Session,
    *,
    employee_id: int,
    leave_type: LeaveType,
    breakdown: dict[int, int],
) -> None:
    """Deduct each year's working days from the employee's balance.

    ``breakdown`` must be the request's **stored** per-year rows, not a
    recomputation: a holiday added after filing would otherwise change what an
    already-approved request costs.

    A missing ``leave_balances`` row is created with the type's current
    allowance, so the first approval establishes the snapshot. The update is
    conditional on the row having room: ``used_days + n <= allowance``. A zero
    row count means the balance was consumed between the check and here, which
    rolls the whole approval back.
    """
    for year, days in breakdown.items():
        stored = db.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee_id,
                LeaveBalance.leave_type_id == leave_type.id,
                LeaveBalance.year == year,
            )
        )

        if stored is None:
            # The row is created already-used, so it needs the same room check
            # the UPDATE branch performs. Without it a first approval could
            # create a row whose used_days exceeds its allowance.
            if days > leave_type.yearly_allowance:
                raise ConflictError(
                    f"Insufficient {leave_type.name} balance for {year}: "
                    f"requested {days} working day(s), "
                    f"{leave_type.yearly_allowance} available.",
                    code="INSUFFICIENT_BALANCE",
                )
            db.add(
                LeaveBalance(
                    employee_id=employee_id,
                    leave_type_id=leave_type.id,
                    year=year,
                    allowance=leave_type.yearly_allowance,
                    used_days=days,
                )
            )
            db.flush()
            continue

        result = db.execute(
            update(LeaveBalance)
            .where(
                LeaveBalance.id == stored.id,
                LeaveBalance.used_days + days <= LeaveBalance.allowance,
            )
            .values(used_days=LeaveBalance.used_days + days)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise ConflictError(
                f"Insufficient {leave_type.name} balance for {year}: "
                f"another approval used the remaining days.",
                code="INSUFFICIENT_BALANCE",
            )


def attach_breakdown(
    request: LeaveRequest, breakdown: dict[int, int]
) -> LeaveRequest:
    """Set ``total_working_days`` and the per-year child rows together.

    The breakdown table is authoritative; the total is its sum, maintained here
    so the two cannot drift.

    Existing rows are **updated in place** rather than replaced. Assigning a
    fresh list would make SQLAlchemy INSERT the new row before DELETEing the old
    one, and ``uq_leave_request_days_request_year`` rejects the duplicate -- a
    PATCH that leaves the year unchanged failed with an ``IntegrityError``.
    """
    by_year = {row.year: row for row in request.days}

    for year, days in breakdown.items():
        if year in by_year:
            by_year[year].working_days = days
        else:
            request.days.append(LeaveRequestDay(year=year, working_days=days))

    for year, row in by_year.items():
        if year not in breakdown:
            request.days.remove(row)

    request.total_working_days = sum(breakdown.values())
    return request
