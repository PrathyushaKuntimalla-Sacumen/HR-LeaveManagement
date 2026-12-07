"""Shared pytest fixtures.

Each test gets its own file-backed SQLite database. File-backed (rather than
in-memory) matters for later concurrency tests: in-memory SQLite cannot model
two independent connections sharing one database.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Base
from app.enums import LeaveStatus, Role
from app.main import create_app
from app.models import (
    Employee,
    Holiday,
    LeaveBalance,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """The app under test, pointed at this test's temporary database."""
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # Entering the client runs the app lifespan, which creates the schema.
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def session_factory(app: FastAPI):
    """A session factory bound to the test database, schema already created."""
    Base.metadata.create_all(bind=app.state.engine)
    return app.state.session_factory


@pytest.fixture
def db(session_factory) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def auth():
    """Build the identity header for an employee.

    Centralised so a typo in the header name cannot masquerade as an
    authorization bug in an endpoint test.
    """

    def _auth(employee: Employee) -> dict[str, str]:
        return {"X-Employee-Id": str(employee.id)}

    return _auth


# --------------------------------------------------------------------------- #
# Factories
# --------------------------------------------------------------------------- #
@pytest.fixture
def make_employee(db: Session):
    def _make(
        name: str = "Test Employee",
        email: str | None = None,
        role: Role = Role.EMPLOYEE,
        manager: Employee | None = None,
    ) -> Employee:
        employee = Employee(
            name=name,
            email=email or f"{name.lower().replace(' ', '.')}@example.com",
            role=role.value,
            manager_id=manager.id if manager else None,
        )
        db.add(employee)
        db.commit()
        db.refresh(employee)
        return employee

    return _make


@pytest.fixture
def make_leave_type(db: Session):
    def _make(name: str = "annual", allowance: int = 20) -> LeaveType:
        leave_type = LeaveType(name=name, yearly_allowance=allowance)
        db.add(leave_type)
        db.commit()
        db.refresh(leave_type)
        return leave_type

    return _make


@pytest.fixture
def make_holiday(db: Session):
    def _make(holiday_date: date, name: str = "Holiday") -> Holiday:
        holiday = Holiday(date=holiday_date, name=name)
        db.add(holiday)
        db.commit()
        return holiday

    return _make


@pytest.fixture
def make_request(db: Session):
    """Insert a leave request plus its per-year breakdown rows directly."""

    def _make(
        employee: Employee,
        leave_type: LeaveType,
        start_date: date,
        end_date: date,
        working_days: dict[int, int] | None = None,
        status: LeaveStatus = LeaveStatus.PENDING,
    ) -> LeaveRequest:
        breakdown = working_days or {start_date.year: 1}
        request = LeaveRequest(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            start_date=start_date,
            end_date=end_date,
            total_working_days=sum(breakdown.values()),
            status=status.value,
        )
        request.days = [
            LeaveRequestDay(year=year, working_days=days)
            for year, days in breakdown.items()
        ]
        db.add(request)
        db.commit()
        db.refresh(request)
        return request

    return _make


@pytest.fixture
def make_balance(db: Session):
    def _make(
        employee: Employee,
        leave_type: LeaveType,
        year: int,
        allowance: int = 20,
        used_days: int = 0,
    ) -> LeaveBalance:
        balance = LeaveBalance(
            employee_id=employee.id,
            leave_type_id=leave_type.id,
            year=year,
            allowance=allowance,
            used_days=used_days,
        )
        db.add(balance)
        db.commit()
        db.refresh(balance)
        return balance

    return _make
