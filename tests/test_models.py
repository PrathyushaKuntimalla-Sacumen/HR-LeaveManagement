"""Stage 2: ORM model behaviour and database constraints.

Business rules are validated in services, but the schema must also refuse bad
data. These tests assert the *specific* constraint that rejects the write, not
merely that some IntegrityError occurred -- otherwise a different, accidental
failure would make the test pass.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import date
from typing import Iterator

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.enums import LeaveStatus, Role
from app.models import (
    Employee,
    Holiday,
    LeaveBalance,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
)


@contextmanager
def constraint_failure(db, name: str | None = None) -> Iterator[None]:
    """Assert that committing raises IntegrityError, naming the constraint."""
    yield
    with pytest.raises(IntegrityError) as excinfo:
        db.commit()
    db.rollback()
    if name is not None:
        assert name in str(excinfo.value.orig), (
            f"expected constraint {name!r}, got: {excinfo.value.orig}"
        )


# --------------------------------------------------------------------------- #
# Schema shape
# --------------------------------------------------------------------------- #
def test_all_six_tables_exist(app) -> None:
    from app.database import Base

    Base.metadata.create_all(bind=app.state.engine)
    tables = set(inspect(app.state.engine).get_table_names())
    assert tables == {
        "employees",
        "leave_types",
        "leave_balances",
        "leave_requests",
        "leave_request_days",
        "holidays",
    }


def test_key_columns_exist(app) -> None:
    from app.database import Base

    Base.metadata.create_all(bind=app.state.engine)
    inspector = inspect(app.state.engine)
    assert {c["name"] for c in inspector.get_columns("leave_request_days")} == {
        "id",
        "leave_request_id",
        "year",
        "working_days",
    }
    assert {c["name"] for c in inspector.get_columns("leave_balances")} == {
        "id",
        "employee_id",
        "leave_type_id",
        "year",
        "allowance",
        "used_days",
    }


def test_overlap_supporting_index_exists(app) -> None:
    from app.database import Base

    Base.metadata.create_all(bind=app.state.engine)
    indexes = {
        index["name"]
        for index in inspect(app.state.engine).get_indexes("leave_requests")
    }
    assert "ix_leave_requests_employee_status_dates" in indexes


# --------------------------------------------------------------------------- #
# Employees
# --------------------------------------------------------------------------- #
def test_employee_role_is_constrained(db) -> None:
    db.add(Employee(name="Bad", email="bad@example.com", role="director"))
    with constraint_failure(db, "ck_employees_role"):
        pass


def test_employee_cannot_manage_themselves(db) -> None:
    employee = Employee(
        name="Self", email="self@example.com", role=Role.MANAGER.value
    )
    db.add(employee)
    db.flush()
    employee.manager_id = employee.id
    with constraint_failure(db, "ck_employees_not_own_manager"):
        pass


def test_employee_email_is_unique(db, make_employee) -> None:
    make_employee(name="One", email="dup@example.com")
    db.add(Employee(name="Two", email="dup@example.com", role=Role.EMPLOYEE.value))
    with constraint_failure(db, "UNIQUE constraint failed: employees.email"):
        pass


def test_manager_must_exist(db) -> None:
    db.add(
        Employee(
            name="Ghost",
            email="ghost@example.com",
            role=Role.EMPLOYEE.value,
            manager_id=999999,
        )
    )
    with constraint_failure(db, "FOREIGN KEY constraint failed"):
        pass


def test_deleting_a_manager_with_reports_is_refused(db, make_employee) -> None:
    manager = make_employee("Boss", role=Role.MANAGER)
    make_employee("Report", manager=manager)
    manager_id = manager.id
    db.delete(manager)
    with constraint_failure(db, "FOREIGN KEY constraint failed"):
        pass
    assert db.get(Employee, manager_id) is not None


# --------------------------------------------------------------------------- #
# Leave types
# --------------------------------------------------------------------------- #
def test_leave_type_allowance_cannot_be_negative(db) -> None:
    db.add(LeaveType(name="negative", yearly_allowance=-1))
    with constraint_failure(db, "ck_leave_types_allowance_non_negative"):
        pass


def test_leave_type_name_is_unique(db, make_leave_type) -> None:
    make_leave_type("annual", 20)
    db.add(LeaveType(name="annual", yearly_allowance=5))
    with constraint_failure(db, "UNIQUE constraint failed: leave_types.name"):
        pass


# --------------------------------------------------------------------------- #
# Balances
# --------------------------------------------------------------------------- #
def test_balance_is_unique_per_employee_type_and_year(
    db, make_employee, make_leave_type
) -> None:
    employee = make_employee("Balance Holder")
    leave_type = make_leave_type("annual", 20)
    db.add_all(
        [
            LeaveBalance(
                employee_id=employee.id,
                leave_type_id=leave_type.id,
                year=2026,
                allowance=20,
            ),
            LeaveBalance(
                employee_id=employee.id,
                leave_type_id=leave_type.id,
                year=2026,
                allowance=20,
            ),
        ]
    )
    # SQLite names UNIQUE violations by column list, not constraint name.
    with constraint_failure(
        db, "UNIQUE constraint failed: leave_balances.employee_id,"
            " leave_balances.leave_type_id, leave_balances.year"
    ):
        pass


def test_balance_used_days_cannot_be_negative(
    db, make_employee, make_leave_type
) -> None:
    employee = make_employee("Negative Balance")
    leave_type = make_leave_type("annual", 20)
    db.add(
        LeaveBalance(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            year=2026,
            allowance=20,
            used_days=-1,
        )
    )
    with constraint_failure(db, "ck_leave_balances_used_non_negative"):
        pass


def test_balance_remaining_property(
    make_balance, make_employee, make_leave_type
) -> None:
    balance = make_balance(
        make_employee("Remaining"), make_leave_type("annual", 20), 2026, used_days=3
    )
    assert balance.remaining == 17


# --------------------------------------------------------------------------- #
# Leave requests
# --------------------------------------------------------------------------- #
def test_request_rejects_reversed_dates(db, make_employee, make_leave_type) -> None:
    employee = make_employee("Reversed")
    leave_type = make_leave_type("annual", 20)
    db.add(
        LeaveRequest(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            start_date=date(2026, 3, 10),
            end_date=date(2026, 3, 9),
            total_working_days=1,
            status=LeaveStatus.PENDING.value,
        )
    )
    with constraint_failure(db, "ck_leave_requests_dates_ordered"):
        pass


def test_request_requires_positive_working_days(
    db, make_employee, make_leave_type
) -> None:
    employee = make_employee("Zero Days")
    leave_type = make_leave_type("annual", 20)
    db.add(
        LeaveRequest(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            start_date=date(2026, 3, 9),
            end_date=date(2026, 3, 9),
            total_working_days=0,
            status=LeaveStatus.PENDING.value,
        )
    )
    with constraint_failure(db, "ck_leave_requests_working_days_positive"):
        pass


def test_request_status_is_constrained(db, make_employee, make_leave_type) -> None:
    employee = make_employee("Bad Status")
    leave_type = make_leave_type("annual", 20)
    db.add(
        LeaveRequest(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            start_date=date(2026, 3, 9),
            end_date=date(2026, 3, 9),
            total_working_days=1,
            status="ESCAPED",
        )
    )
    with constraint_failure(db, "ck_leave_requests_status"):
        pass


def test_request_defaults_to_pending(db, make_employee, make_leave_type) -> None:
    employee = make_employee("Default Status")
    leave_type = make_leave_type("annual", 20)
    request = LeaveRequest(
        employee_id=employee.id,
        leave_type_id=leave_type.id,
        start_date=date(2026, 3, 9),
        end_date=date(2026, 3, 9),
        total_working_days=1,
    )
    db.add(request)
    db.commit()
    db.refresh(request)
    assert request.status == LeaveStatus.PENDING.value


def test_request_timestamps_are_populated_and_updated_on_change(
    db, make_employee, make_leave_type
) -> None:
    employee = make_employee("Timestamps")
    leave_type = make_leave_type("annual", 20)
    request = LeaveRequest(
        employee_id=employee.id,
        leave_type_id=leave_type.id,
        start_date=date(2026, 3, 9),
        end_date=date(2026, 3, 9),
        total_working_days=1,
    )
    db.add(request)
    db.commit()
    db.refresh(request)
    created_at, updated_at = request.created_at, request.updated_at
    assert created_at is not None and updated_at is not None

    time.sleep(0.01)
    request.total_working_days = 2
    db.commit()
    db.refresh(request)

    assert request.created_at == created_at
    assert request.updated_at > updated_at


# --------------------------------------------------------------------------- #
# Per-year breakdown
# --------------------------------------------------------------------------- #
def test_working_days_by_year_is_derived_from_breakdown(
    db, make_employee, make_leave_type, make_request
) -> None:
    request = make_request(
        make_employee("Cross Year"),
        make_leave_type("annual", 20),
        date(2026, 12, 31),
        date(2027, 1, 5),
        working_days={2026: 1, 2027: 2},
    )
    request_id = request.id
    db.expire_all()
    stored = db.get(LeaveRequest, request_id)
    assert stored.total_working_days == 3
    assert stored.working_days_by_year == {2026: 1, 2027: 2}


def test_breakdown_rows_are_unique_per_request_and_year(
    db, make_employee, make_leave_type, make_request
) -> None:
    request = make_request(
        make_employee("Duplicate Year"),
        make_leave_type("annual", 20),
        date(2026, 3, 9),
        date(2026, 3, 10),
    )
    db.add(LeaveRequestDay(leave_request_id=request.id, year=2026, working_days=1))
    with constraint_failure(
        db,
        "UNIQUE constraint failed: leave_request_days.leave_request_id,"
        " leave_request_days.year",
    ):
        pass


def test_breakdown_requires_positive_days(
    db, make_employee, make_leave_type, make_request
) -> None:
    request = make_request(
        make_employee("Zero Breakdown"),
        make_leave_type("annual", 20),
        date(2026, 3, 9),
        date(2026, 3, 10),
    )
    db.add(LeaveRequestDay(leave_request_id=request.id, year=2027, working_days=0))
    with constraint_failure(db, "ck_leave_request_days_positive"):
        pass


def test_breakdown_rows_cascade_when_request_is_deleted(
    db, make_employee, make_leave_type, make_request
) -> None:
    request = make_request(
        make_employee("Cascade"),
        make_leave_type("annual", 20),
        date(2026, 3, 9),
        date(2026, 3, 10),
    )
    request_id = request.id
    db.delete(request)
    db.commit()
    remaining = db.scalars(
        select(LeaveRequestDay).where(LeaveRequestDay.leave_request_id == request_id)
    ).all()
    assert remaining == []


# --------------------------------------------------------------------------- #
# Holidays and referential integrity
# --------------------------------------------------------------------------- #
def test_holiday_date_is_unique(db, make_holiday) -> None:
    make_holiday(date(2026, 12, 25), "Christmas")
    db.add(Holiday(date=date(2026, 12, 25), name="Christmas again"))
    with constraint_failure(db, "UNIQUE constraint failed: holidays.date"):
        pass


def test_leave_type_with_requests_cannot_be_deleted(
    db, make_employee, make_leave_type, make_request
) -> None:
    leave_type = make_leave_type("protected", 20)
    make_request(
        make_employee("Referenced"),
        leave_type,
        date(2026, 3, 9),
        date(2026, 3, 9),
    )
    leave_type_id = leave_type.id
    db.delete(leave_type)
    with constraint_failure(db, "FOREIGN KEY constraint failed"):
        pass
    assert db.get(LeaveType, leave_type_id) is not None


def test_employee_with_requests_cannot_be_deleted(
    db, make_employee, make_leave_type, make_request
) -> None:
    employee = make_employee("Has Request")
    make_request(employee, make_leave_type("annual", 20), date(2026, 3, 9), date(2026, 3, 9))
    employee_id = employee.id
    db.delete(employee)
    with constraint_failure(db, "FOREIGN KEY constraint failed"):
        pass
    assert db.get(Employee, employee_id) is not None
