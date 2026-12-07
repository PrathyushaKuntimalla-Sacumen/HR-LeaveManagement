"""Leave-type CRUD.

Writes are HR-only; every authenticated employee may read the catalogue.
Deleting a type that is still referenced is refused: both foreign keys pointing
at ``leave_types`` are ``RESTRICT``, so the alternative is an ``IntegrityError``
reaching the client as a 500.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import write_transaction
from app.deps import get_current_employee, get_db, require_hr
from app.errors import ConflictError
from app.models import Employee, LeaveBalance, LeaveRequest, LeaveType
from app.routers._common import changes, get_or_404
from app.routers._pagination import build_page, paginate, pagination_params
from app.schemas import LeaveTypeCreate, LeaveTypeRead, LeaveTypeUpdate, Page

router = APIRouter(prefix="/leave-types", tags=["leave-types"])


def _name_in_use(db: Session, name: str, *, exclude_id: int | None = None) -> bool:
    query = select(LeaveType.id).where(LeaveType.name == name)
    if exclude_id is not None:
        query = query.where(LeaveType.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


@router.post("", response_model=LeaveTypeRead, status_code=201)
def create_leave_type(
    payload: LeaveTypeCreate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> LeaveType:
    """Create a leave type. HR only."""
    with write_transaction(db):
        if _name_in_use(db, payload.name):
            raise ConflictError(
                f"A leave type named {payload.name!r} already exists.",
                code="NAME_IN_USE",
            )
        leave_type = LeaveType(
            name=payload.name, yearly_allowance=payload.yearly_allowance
        )
        db.add(leave_type)
        db.flush()
    return leave_type


@router.get("", response_model=Page[LeaveTypeRead])
def list_leave_types(
    pagination: tuple[int, int] = Depends(pagination_params),
    db: Session = Depends(get_db),
    _: Employee = Depends(get_current_employee),
) -> Page[LeaveTypeRead]:
    """List the leave-type catalogue, one page at a time."""
    page, page_size = pagination
    query = select(LeaveType).order_by(LeaveType.id)

    rows, total = paginate(db, query, page=page, page_size=page_size)
    return build_page(rows, total=total, page=page, page_size=page_size)


@router.get("/{leave_type_id}", response_model=LeaveTypeRead)
def get_leave_type(
    leave_type_id: int,
    db: Session = Depends(get_db),
    _: Employee = Depends(get_current_employee),
) -> LeaveType:
    """Read one leave type."""
    return get_or_404(db, LeaveType, leave_type_id, "leave type")


@router.patch("/{leave_type_id}", response_model=LeaveTypeRead)
def update_leave_type(
    leave_type_id: int,
    payload: LeaveTypeUpdate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> LeaveType:
    """Update a leave type. HR only.

    Changing ``yearly_allowance`` affects future balances only; existing
    ``leave_balances`` rows keep the allowance snapshotted when they were created.
    """
    with write_transaction(db):
        leave_type = get_or_404(db, LeaveType, leave_type_id, "leave type")
        supplied = changes(payload)

        if "name" in supplied and _name_in_use(
            db, supplied["name"], exclude_id=leave_type.id
        ):
            raise ConflictError(
                f"A leave type named {supplied['name']!r} already exists.",
                code="NAME_IN_USE",
            )

        for field, value in supplied.items():
            setattr(leave_type, field, value)
        db.flush()
    return leave_type


@router.delete("/{leave_type_id}", status_code=204)
def delete_leave_type(
    leave_type_id: int,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> None:
    """Delete an unreferenced leave type. HR only."""
    with write_transaction(db):
        leave_type = get_or_404(db, LeaveType, leave_type_id, "leave type")

        referenced_by_request = db.scalar(
            select(LeaveRequest.id)
            .where(LeaveRequest.leave_type_id == leave_type.id)
            .limit(1)
        )
        referenced_by_balance = db.scalar(
            select(LeaveBalance.id)
            .where(LeaveBalance.leave_type_id == leave_type.id)
            .limit(1)
        )
        if referenced_by_request is not None or referenced_by_balance is not None:
            raise ConflictError(
                "This leave type is referenced by existing leave records or "
                "balances, so it cannot be deleted.",
                code="LEAVE_TYPE_IN_USE",
            )

        db.delete(leave_type)
    return None
