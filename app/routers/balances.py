"""Balance reads.

A balance row is created lazily when a request is approved (Stage 6), so an
employee who has filed nothing yet has no rows at all. The endpoint therefore
returns **one row per leave type**, using the stored balance when it exists and
falling back to the type's ``yearly_allowance`` with nothing used. That keeps the
response useful before any request exists and matches the snapshot rule: a
stored row always wins over the type's current allowance.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import get_current_employee, get_db, visible_employee_ids
from app.errors import NotFoundError
from app.models import Employee, LeaveBalance, LeaveType
from app.schemas import LeaveBalanceRead

router = APIRouter(prefix="/employees", tags=["balances"])


@router.get("/{employee_id}/balances", response_model=list[LeaveBalanceRead])
def list_balances(
    employee_id: int,
    year: int | None = Query(default=None, ge=1970, le=9999),
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> list[LeaveBalanceRead]:
    """Return one balance row per leave type for ``year`` (default: this year)."""
    # An employee outside the caller's scope is reported as absent, consistent
    # with GET /employees/{id}.
    if employee_id not in visible_employee_ids(db, actor):
        raise NotFoundError(f"No employee exists with id {employee_id}.")

    resolved_year = year if year is not None else date.today().year
    leave_types = list(db.scalars(select(LeaveType).order_by(LeaveType.id)))
    stored = {
        balance.leave_type_id: balance
        for balance in db.scalars(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == employee_id,
                LeaveBalance.year == resolved_year,
            )
        )
    }

    return [
        LeaveBalanceRead(
            leave_type_id=leave_type.id,
            year=resolved_year,
            allowance=(
                stored[leave_type.id].allowance
                if leave_type.id in stored
                else leave_type.yearly_allowance
            ),
            used_days=(
                stored[leave_type.id].used_days if leave_type.id in stored else 0
            ),
            remaining=(
                stored[leave_type.id].remaining
                if leave_type.id in stored
                else leave_type.yearly_allowance
            ),
        )
        for leave_type in leave_types
    ]
