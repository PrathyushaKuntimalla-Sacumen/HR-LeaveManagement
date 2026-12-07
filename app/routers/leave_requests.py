"""Leave requests: filing, editing, and the decision workflow.

* ``POST /leave-requests`` — an employee files for themselves.
* ``PATCH /leave-requests/{id}`` — the owner edits a PENDING request.
* ``POST /leave-requests/{id}/approve`` — the direct manager approves.
* ``POST /leave-requests/{id}/reject`` — the direct manager rejects.
* ``POST /leave-requests/{id}/cancel`` — the owner cancels before it starts.

There is no ``DELETE``: cancellation is the delete semantic and preserves
history. There is no ``GET`` yet; listing is Stage 8.

Everything is scoped so an unrelated caller cannot tell whether a request
exists: a request outside ``visible_employee_ids`` is a 404. Approval and
rejection are narrower than that scope — a manager can see a skip-level report's
request but still may not decide it, which is a 403.

Every write runs inside ``write_transaction`` (``BEGIN IMMEDIATE``), and each
state change is a conditional ``UPDATE ... WHERE status='PENDING'``, so two
simultaneous decisions cannot both succeed.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import write_transaction
from app.deps import get_current_employee, get_db, visible_employee_ids
from app.enums import LeaveStatus
from app.errors import ConflictError, ForbiddenError, NotFoundError, UnprocessableError
from app.models import Employee, LeaveRequest, LeaveType
from app.routers._common import changes, get_or_404
from app.routers._pagination import build_page, paginate, pagination_params
from app.schemas import (
    LeaveRequestCreate,
    LeaveRequestRead,
    LeaveRequestUpdate,
    Page,
)
from app.services import leave_requests as service
from app.services.request_filters import apply_filters

router = APIRouter(prefix="/leave-requests", tags=["leave-requests"])


def _visible_request_or_404(
    db: Session, actor: Employee, request_id: int
) -> LeaveRequest:
    """Load a request the caller may act on, or report it absent.

    Check order is identity (already resolved) -> authorization -> state. A
    request belonging to someone outside the caller's scope is a 404 rather than
    a 403, so a stranger's request cannot be probed for.
    """
    request = get_or_404(db, LeaveRequest, request_id, "leave request")
    if request.employee_id not in visible_employee_ids(db, actor):
        raise NotFoundError(f"No leave request exists with id {request_id}.")
    return request


def _leave_type_or_404(db: Session, leave_type_id: int) -> LeaveType:
    return get_or_404(db, LeaveType, leave_type_id, "leave type")


def _apply_rules(
    db: Session,
    *,
    employee_id: int,
    leave_type: LeaveType,
    start_date,
    end_date,
    exclude_request_id: int | None = None,
) -> dict[int, int]:
    """Run the creation-time rules and return the per-year breakdown.

    Order: the range's own validity (422) before conflicts with stored state
    (409). A range with no working days is malformed regardless of what else
    exists, so the client is told that first.
    """
    breakdown = service.working_day_breakdown(db, start_date, end_date)
    service.ensure_no_overlap(
        db,
        employee_id=employee_id,
        start_date=start_date,
        end_date=end_date,
        exclude_request_id=exclude_request_id,
    )
    service.ensure_balance_available(
        db,
        employee_id=employee_id,
        leave_type=leave_type,
        breakdown=breakdown,
    )
    return breakdown


@router.get("", response_model=Page[LeaveRequestRead])
def list_leave_requests(
    pagination: tuple[int, int] = Depends(pagination_params),
    statuses: list[LeaveStatus] | None = Query(
        default=None,
        alias="status",
        description="Repeatable: status=PENDING&status=APPROVED",
    ),
    leave_type_id: int | None = Query(default=None, ge=1),
    employee_id: int | None = Query(default=None, ge=1),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> Page[LeaveRequestRead]:
    """List the leave requests the caller may see, with filters.

    Scope is the same as elsewhere: HR sees everything, everyone else sees
    their own requests and their direct reports'. Filters can only narrow that
    set, never widen it -- an ``employee_id`` outside scope yields an empty page
    rather than someone else's leave.

    ``from_date``/``to_date`` select requests that **overlap** the window, so a
    request spanning the window boundary is included.
    """
    page, page_size = pagination
    if from_date is not None and to_date is not None and to_date < from_date:
        raise UnprocessableError(
            "to_date must be on or after from_date.",
            code="INVALID_DATE_RANGE",
        )

    visible = visible_employee_ids(db, actor)
    query = select(LeaveRequest).where(LeaveRequest.employee_id.in_(visible))

    query = apply_filters(
        query,
        statuses=frozenset(status.value for status in statuses) if statuses else None,
        leave_type_id=leave_type_id,
        employee_id=employee_id,
        from_date=from_date,
        to_date=to_date,
    ).order_by(LeaveRequest.start_date, LeaveRequest.id)

    rows, total = paginate(db, query, page=page, page_size=page_size)
    return build_page(rows, total=total, page=page, page_size=page_size)


@router.post("", response_model=LeaveRequestRead, status_code=201)
def create_leave_request(
    payload: LeaveRequestCreate,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> LeaveRequest:
    """File a leave request for yourself.

    Any authenticated employee may file. The request is created ``PENDING``;
    the direct manager decides it in Stage 6.
    """
    # ``write_transaction`` ends any implicit transaction first, which expires
    # the actor object. Cache its id so the re-query is deliberate.
    actor_id = actor.id

    with write_transaction(db):
        employee = get_or_404(db, Employee, actor_id, "employee")
        service.ensure_has_manager(employee)
        leave_type = _leave_type_or_404(db, payload.leave_type_id)

        breakdown = _apply_rules(
            db,
            employee_id=employee.id,
            leave_type=leave_type,
            start_date=payload.start_date,
            end_date=payload.end_date,
        )

        request = LeaveRequest(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            reason=payload.reason,
            status=LeaveStatus.PENDING.value,
        )
        service.attach_breakdown(request, breakdown)
        db.add(request)
        db.flush()
    return request


def _reload(db: Session, request_id: int) -> LeaveRequest:
    """Re-read the row after a conditional UPDATE.

    The UPDATE bypasses the ORM identity map (``synchronize_session=False``), so
    the object loaded before it still holds the old status. Expiring it makes the
    response reflect the database.
    """
    db.expire_all()
    return get_or_404(db, LeaveRequest, request_id, "leave request")


def _decide(
    db: Session,
    *,
    actor: Employee,
    request_id: int,
    new_status: LeaveStatus,
    deduct: bool,
) -> LeaveRequest:
    """Shared approve/reject body: authorize, transition, then deduct if needed."""
    actor_id = actor.id

    request = _visible_request_or_404(db, actor, request_id)
    service.ensure_may_decide(db, actor, request)
    service.ensure_decidable(request)

    if not service.transition(
        db,
        request_id=request.id,
        new_status=new_status,
        decided_by=actor_id,
    ):
        # Lost the race: another caller decided the request between the read
        # above and this UPDATE. The whole transaction rolls back.
        raise ConflictError(
            "This request was already decided by another request.",
            code="ALREADY_DECIDED",
        )

    if deduct:
        leave_type = get_or_404(db, LeaveType, request.leave_type_id, "leave type")
        # The stored per-year rows are what the request actually costs; a holiday
        # added since filing must not change it.
        service.deduct_balance(
            db,
            employee_id=request.employee_id,
            leave_type=leave_type,
            breakdown=request.working_days_by_year,
        )

    return _reload(db, request.id)


@router.post("/{request_id}/approve", response_model=LeaveRequestRead)
def approve_leave_request(
    request_id: int,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> LeaveRequest:
    """Approve a PENDING request. The employee's direct manager only.

    Approval deducts the per-year working days from the balance in the same
    transaction as the status change. If any year is short, nothing is written.
    """
    with write_transaction(db):
        return _decide(
            db,
            actor=actor,
            request_id=request_id,
            new_status=LeaveStatus.APPROVED,
            deduct=True,
        )


@router.post("/{request_id}/reject", response_model=LeaveRequestRead)
def reject_leave_request(
    request_id: int,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> LeaveRequest:
    """Reject a PENDING request. The employee's direct manager only.

    No balance is touched: nothing was deducted before approval.
    """
    with write_transaction(db):
        return _decide(
            db,
            actor=actor,
            request_id=request_id,
            new_status=LeaveStatus.REJECTED,
            deduct=False,
        )


@router.post("/{request_id}/cancel", response_model=LeaveRequestRead)
def cancel_leave_request(
    request_id: int,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> LeaveRequest:
    """Cancel your own PENDING request before it starts.

    A manager can see a report's request but cannot cancel it: the caller must
    be the owner. If the request has already started, the answer is 409 -- there
    is no retroactive cancellation.
    """
    actor_id = actor.id

    with write_transaction(db):
        request = _visible_request_or_404(db, actor, request_id)
        if request.employee_id != actor_id:
            raise ForbiddenError(
                "Only the employee who filed a request may cancel it.",
                code="FORBIDDEN",
            )
        service.ensure_cancellable(request, date.today())

        if not service.transition(
            db,
            request_id=request.id,
            new_status=LeaveStatus.CANCELLED,
            decided_by=actor_id,
            not_before=date.today(),
        ):
            raise ConflictError(
                "This request was already decided by another request.",
                code="ALREADY_DECIDED",
            )

        return _reload(db, request.id)


@router.patch("/{request_id}", response_model=LeaveRequestRead)
def update_leave_request(
    request_id: int,
    payload: LeaveRequestUpdate,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> LeaveRequest:
    """Edit your own PENDING leave request.

    Either date may be sent alone; the stored value fills the other, and the
    merged range is re-validated. Changing ``leave_type_id`` re-runs the balance
    check against the new type.
    """
    actor_id = actor.id

    with write_transaction(db):
        request = _visible_request_or_404(db, actor, request_id)
        if request.employee_id != actor_id:
            raise ForbiddenError(
                "Only the employee who filed a request may edit it.",
                code="FORBIDDEN",
            )
        if request.status != LeaveStatus.PENDING.value:
            raise ConflictError(
                f"A {request.status} request can no longer be edited.",
                code="NOT_PENDING",
            )

        supplied = changes(payload, nullable=frozenset({"reason"}))

        start_date = supplied.get("start_date", request.start_date)
        end_date = supplied.get("end_date", request.end_date)
        if end_date < start_date:
            # The schema only sees both dates when both are sent; a PATCH of one
            # date is validated against the stored other here.
            raise ConflictError(
                "end_date must be on or after start_date.",
                code="INVALID_DATE_RANGE",
            )

        leave_type = (
            _leave_type_or_404(db, supplied["leave_type_id"])
            if "leave_type_id" in supplied
            else get_or_404(db, LeaveType, request.leave_type_id, "leave type")
        )

        breakdown = _apply_rules(
            db,
            employee_id=request.employee_id,
            leave_type=leave_type,
            start_date=start_date,
            end_date=end_date,
            exclude_request_id=request.id,
        )

        request.start_date = start_date
        request.end_date = end_date
        request.leave_type_id = leave_type.id
        if "reason" in supplied:
            request.reason = supplied["reason"]
        service.attach_breakdown(request, breakdown)
        db.flush()
    return request
