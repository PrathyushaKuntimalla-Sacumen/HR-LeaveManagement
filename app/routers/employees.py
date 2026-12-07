"""Employee CRUD.

Writes are HR-only. Reads are scoped by ``visible_employee_ids``: HR sees
everybody, everyone else sees themselves plus their direct reports. A record
outside that scope is reported as **404**, not 403, so a caller cannot probe for
the existence of employees they are not allowed to see.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import write_transaction
from app.deps import (
    get_current_employee,
    get_db,
    require_hr,
    visible_employee_ids,
)
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.models import Employee, LeaveRequest
from app.routers._common import changes, get_or_404
from app.routers._pagination import build_page, paginate, pagination_params
from app.schemas import EmployeeCreate, EmployeeRead, EmployeeUpdate, Page

router = APIRouter(prefix="/employees", tags=["employees"])


def _email_in_use(db: Session, email: str, *, exclude_id: int | None = None) -> bool:
    """Case-insensitive lookup; addresses are stored lowercased."""
    query = select(Employee.id).where(func.lower(Employee.email) == email.lower())
    if exclude_id is not None:
        query = query.where(Employee.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


def _ensure_manager_exists(db: Session, manager_id: int | None) -> None:
    if manager_id is not None and db.get(Employee, manager_id) is None:
        raise BadRequestError(
            f"No employee exists with id {manager_id}.",
            code="UNKNOWN_MANAGER",
        )


def _ensure_visible(db: Session, actor: Employee, target: Employee) -> None:
    """Treat an out-of-scope employee as absent."""
    if target.id not in visible_employee_ids(db, actor):
        raise NotFoundError(f"No employee exists with id {target.id}.")


@router.post("", response_model=EmployeeRead, status_code=201)
def create_employee(
    payload: EmployeeCreate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> Employee:
    """Create an employee. HR only."""
    email = payload.email.lower()

    # ``BEGIN IMMEDIATE`` holds the write lock across the check and the insert,
    # so two concurrent creates of the same email cannot both pass the check.
    with write_transaction(db):
        _ensure_manager_exists(db, payload.manager_id)
        if _email_in_use(db, email):
            raise ConflictError(
                f"An employee with email {email} already exists.",
                code="EMAIL_IN_USE",
            )
        employee = Employee(
            name=payload.name,
            email=email,
            role=payload.role.value,
            manager_id=payload.manager_id,
        )
        db.add(employee)
        db.flush()
    return employee


@router.get("", response_model=Page[EmployeeRead])
def list_employees(
    pagination: tuple[int, int] = Depends(pagination_params),
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> Page[EmployeeRead]:
    """List the employees the caller may see, one page at a time."""
    page, page_size = pagination
    ids = visible_employee_ids(db, actor)
    query = select(Employee).where(Employee.id.in_(ids)).order_by(Employee.id)

    rows, total = paginate(db, query, page=page, page_size=page_size)
    return build_page(rows, total=total, page=page, page_size=page_size)


@router.get("/{employee_id}", response_model=EmployeeRead)
def get_employee(
    employee_id: int,
    db: Session = Depends(get_db),
    actor: Employee = Depends(get_current_employee),
) -> Employee:
    """Read one employee the caller may see."""
    target = get_or_404(db, Employee, employee_id, "employee")
    _ensure_visible(db, actor, target)
    return target


@router.patch("/{employee_id}", response_model=EmployeeRead)
def update_employee(
    employee_id: int,
    payload: EmployeeUpdate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> Employee:
    """Update an employee. HR only. ``manager_id: null`` unassigns the manager."""
    with write_transaction(db):
        employee = get_or_404(db, Employee, employee_id, "employee")
        supplied = changes(payload, nullable=frozenset({"manager_id"}))

        if "manager_id" in supplied:
            manager_id = supplied["manager_id"]
            if manager_id is not None and manager_id == employee.id:
                raise BadRequestError(
                    "An employee cannot be their own manager.",
                    code="INVALID_MANAGER",
                )
            _ensure_manager_exists(db, manager_id)

        if "email" in supplied:
            supplied["email"] = supplied["email"].lower()
            if _email_in_use(db, supplied["email"], exclude_id=employee.id):
                raise ConflictError(
                    f"An employee with email {supplied['email']} already exists.",
                    code="EMAIL_IN_USE",
                )

        if "role" in supplied:
            supplied["role"] = supplied["role"].value

        for field, value in supplied.items():
            setattr(employee, field, value)
        db.flush()
    return employee


@router.delete("/{employee_id}", status_code=204)
def delete_employee(
    employee_id: int,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> None:
    """Delete an employee who has no reports and no leave history. HR only."""
    with write_transaction(db):
        employee = get_or_404(db, Employee, employee_id, "employee")

        has_reports = db.scalar(
            select(Employee.id).where(Employee.manager_id == employee.id).limit(1)
        )
        if has_reports is not None:
            raise ConflictError(
                "This employee is another employee's manager. "
                "Reassign their reports before deleting.",
                code="EMPLOYEE_IS_MANAGER",
            )

        # ``decided_by`` matters as much as ``employee_id``: both are RESTRICT
        # foreign keys, and skipping either one would surface as a 500.
        has_leave_records = db.scalar(
            select(LeaveRequest.id)
            .where(
                (LeaveRequest.employee_id == employee.id)
                | (LeaveRequest.decided_by == employee.id)
            )
            .limit(1)
        )
        if has_leave_records is not None:
            raise ConflictError(
                "This employee has leave records, which are kept as history. "
                "The employee cannot be deleted.",
                code="EMPLOYEE_HAS_LEAVE_RECORDS",
            )

        db.delete(employee)
    return None
