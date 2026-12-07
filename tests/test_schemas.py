"""Stage 2: Pydantic schema validation and serialisation."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.enums import LeaveStatus, Role
from app.models import Employee as EmployeeModel
from app.schemas import (
    EmployeeCreate,
    EmployeeRead,
    HolidayCreate,
    LeaveBalanceRead,
    LeaveRequestCreate,
    LeaveRequestRead,
    LeaveRequestUpdate,
    LeaveTypeCreate,
    LeaveTypeRead,
    LeaveTypeUpdate,
    Page,
)


# --------------------------------------------------------------------------- #
# Employees
# --------------------------------------------------------------------------- #
def test_employee_create_defaults_to_employee_role() -> None:
    payload = EmployeeCreate(name="Alice", email="alice@example.com")
    assert payload.role is Role.EMPLOYEE
    assert payload.manager_id is None


def test_employee_create_accepts_manager_role() -> None:
    payload = EmployeeCreate(
        name="Marco", email="marco@example.com", role="manager", manager_id=1
    )
    assert payload.role is Role.MANAGER


def test_employee_create_rejects_unknown_role() -> None:
    with pytest.raises(ValidationError):
        EmployeeCreate(name="X", email="x@example.com", role="director")


def test_employee_create_rejects_invalid_email() -> None:
    with pytest.raises(ValidationError):
        EmployeeCreate(name="X", email="not-an-email")


def test_employee_create_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        EmployeeCreate(name="", email="x@example.com")


def test_employee_create_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        EmployeeCreate(name="X", email="x@example.com", salary=100)  # type: ignore[call-arg]


def test_employee_read_from_orm_object() -> None:
    model = EmployeeModel(
        id=1,
        name="Alice",
        email="alice@example.com",
        role=Role.EMPLOYEE.value,
        manager_id=None,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    payload = EmployeeRead.model_validate(model)
    assert payload.role is Role.EMPLOYEE


# --------------------------------------------------------------------------- #
# Leave types
# --------------------------------------------------------------------------- #
def test_leave_type_rejects_negative_allowance() -> None:
    with pytest.raises(ValidationError):
        LeaveTypeCreate(name="annual", yearly_allowance=-1)


def test_leave_type_update_allows_partial_fields() -> None:
    payload = LeaveTypeUpdate(yearly_allowance=25)
    assert payload.name is None
    assert payload.yearly_allowance == 25


def test_leave_type_read_serialises() -> None:
    assert LeaveTypeRead(id=1, name="annual", yearly_allowance=20).model_dump() == {
        "id": 1,
        "name": "annual",
        "yearly_allowance": 20,
    }


# --------------------------------------------------------------------------- #
# Holidays
# --------------------------------------------------------------------------- #
def test_holiday_requires_iso_date() -> None:
    payload = HolidayCreate(date="2026-12-25", name="Christmas")  # type: ignore[arg-type]
    assert payload.date == date(2026, 12, 25)


def test_holiday_rejects_invalid_date() -> None:
    with pytest.raises(ValidationError):
        HolidayCreate(date="25-12-2026", name="Christmas")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Balances
# --------------------------------------------------------------------------- #
def test_balance_read_includes_remaining() -> None:
    payload = LeaveBalanceRead(
        leave_type_id=1, year=2026, allowance=20, used_days=5, remaining=15
    )
    assert payload.remaining == 15


# --------------------------------------------------------------------------- #
# Leave requests
# --------------------------------------------------------------------------- #
def test_request_create_accepts_ordered_dates() -> None:
    payload = LeaveRequestCreate(
        leave_type_id=1, start_date=date(2026, 3, 9), end_date=date(2026, 3, 9)
    )
    assert payload.start_date == payload.end_date


def test_request_create_rejects_reversed_dates() -> None:
    with pytest.raises(ValidationError) as excinfo:
        LeaveRequestCreate(
            leave_type_id=1,
            start_date=date(2026, 3, 10),
            end_date=date(2026, 3, 9),
        )
    assert "end_date must be on or after start_date" in str(excinfo.value)


def test_request_update_rejects_reversed_dates_when_both_given() -> None:
    with pytest.raises(ValidationError):
        LeaveRequestUpdate(
            start_date=date(2026, 3, 10), end_date=date(2026, 3, 9)
        )


def test_request_update_allows_single_date() -> None:
    payload = LeaveRequestUpdate(end_date=date(2026, 3, 9))
    assert payload.start_date is None


def test_request_read_includes_per_year_breakdown() -> None:
    payload = LeaveRequestRead(
        id=1,
        employee_id=1,
        leave_type_id=1,
        start_date=date(2026, 12, 31),
        end_date=date(2027, 1, 5),
        total_working_days=3,
        working_days_by_year={2026: 1, 2027: 2},
        reason=None,
        status=LeaveStatus.PENDING,
        decided_by=None,
        decided_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert payload.model_dump(mode="json")["working_days_by_year"] == {
        "2026": 1,
        "2027": 2,
    }


# --------------------------------------------------------------------------- #
# Envelopes
# --------------------------------------------------------------------------- #
def test_page_envelope_serialises_items() -> None:
    page = Page[LeaveTypeRead](
        items=[LeaveTypeRead(id=1, name="annual", yearly_allowance=20)],
        total=1,
        page=1,
        page_size=20,
        pages=1,
    )
    assert page.model_dump()["items"][0]["name"] == "annual"
