"""Pydantic v2 schemas.

Conventions:

* ``StrictModel`` is used for request bodies: unknown fields are rejected.
* ``ORMModel`` is used for responses read from SQLAlchemy objects.
* Cross-field date ordering is validated here so malformed input fails with a
  ``422`` before any business logic runs; the database repeats the check.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.enums import LeaveStatus, Role

T = TypeVar("T")

#: Alias used where a field is named ``date`` and would otherwise shadow the type.
_Date = date


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- #
# Employees
# --------------------------------------------------------------------------- #
class EmployeeCreate(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    role: Role = Role.EMPLOYEE
    manager_id: int | None = None


class EmployeeUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    role: Role | None = None
    manager_id: int | None = None


class EmployeeRead(ORMModel):
    id: int
    name: str
    email: str
    role: Role
    manager_id: int | None
    created_at: datetime


# --------------------------------------------------------------------------- #
# Leave types
# --------------------------------------------------------------------------- #
class LeaveTypeCreate(StrictModel):
    name: str = Field(min_length=1, max_length=50)
    yearly_allowance: int = Field(ge=0)


class LeaveTypeUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    yearly_allowance: int | None = Field(default=None, ge=0)


class LeaveTypeRead(ORMModel):
    id: int
    name: str
    yearly_allowance: int


# --------------------------------------------------------------------------- #
# Balances
# --------------------------------------------------------------------------- #
class LeaveBalanceRead(ORMModel):
    leave_type_id: int
    year: int
    allowance: int
    used_days: int
    remaining: int


# --------------------------------------------------------------------------- #
# Holidays
# --------------------------------------------------------------------------- #
class HolidayCreate(StrictModel):
    date: date
    name: str = Field(min_length=1, max_length=100)


class HolidayUpdate(StrictModel):
    # A field called ``date`` shadows the imported ``date`` type inside the class
    # body, so the annotation uses this alias. ``= None`` on the field is also
    # required: in Pydantic v2 an ``X | None`` annotation without a default is a
    # required field.
    date: _Date | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)


class HolidayRead(ORMModel):
    id: int
    date: date
    name: str


# --------------------------------------------------------------------------- #
# Leave requests
# --------------------------------------------------------------------------- #
class LeaveRequestCreate(StrictModel):
    leave_type_id: int
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _dates_ordered(self) -> "LeaveRequestCreate":
        # Raises a ``value_error``, whose ``ctx`` is not JSON-serialisable;
        # ``app/errors.py`` runs the errors through ``jsonable_encoder`` so this
        # reaches the client as a 422 rather than a 500.
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class LeaveRequestUpdate(StrictModel):
    """PATCH body.

    Either date may be supplied alone; the service merges with the stored
    values before re-validating. If both are present here, they are checked
    immediately so obviously bad input fails fast.
    """

    leave_type_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _dates_ordered_when_both_given(self) -> "LeaveRequestUpdate":
        if (
            self.start_date is not None
            and self.end_date is not None
            and self.end_date < self.start_date
        ):
            raise ValueError("end_date must be on or after start_date")
        return self


class LeaveRequestRead(ORMModel):
    id: int
    employee_id: int
    leave_type_id: int
    start_date: date
    end_date: date
    total_working_days: int
    working_days_by_year: dict[int, int]
    reason: str | None
    status: LeaveStatus
    decided_by: int | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- #
# Shared envelopes
# --------------------------------------------------------------------------- #
class Page(BaseModel, Generic[T]):
    """Envelope for every paginated list.

    ``total`` is the count before slicing, so a client can compute how many
    pages exist without fetching them. ``pages`` is derived, not stored.
    """

    items: list[T]
    total: int
    page: int
    page_size: int
    pages: int

    @classmethod
    def of(cls, items: list[T], *, total: int, page: int, page_size: int) -> "Page[T]":
        """Build the envelope, deriving ``pages`` from ``total`` and ``page_size``."""
        pages = (total + page_size - 1) // page_size if total else 0
        return cls(
            items=items, total=total, page=page, page_size=page_size, pages=pages
        )


class ErrorResponse(BaseModel):
    detail: Any
    code: str
