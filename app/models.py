"""SQLAlchemy ORM models.

Business invariants that the database can enforce are also expressed as
constraints here, as defence in depth behind the service layer. Services still
validate first, so clients see a clear ``409``/``422``; the constraints are the
backstop that protects the data regardless of entry point.

Two modelling points worth noting:

* ``leave_balances`` is a real table keyed by ``(employee, leave_type, year)``.
  That makes "deducted on approval" observable and allows a conditional
  ``UPDATE ... WHERE used_days + n <= allowance`` at approval time.
* ``leave_request_days`` stores the working-day count per calendar year, so a
  request that spans New Year is validated against and deducted from each
  year's balance. ``leave_requests.total_working_days`` is the sum, maintained
  by the service in the same transaction.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.enums import LeaveStatus, Role

_ROLE_VALUES = ", ".join(f"'{role.value}'" for role in Role)
_STATUS_VALUES = ", ".join(f"'{status.value}'" for status in LeaveStatus)


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp. SQLite stores it without tz information."""
    return datetime.now(timezone.utc)


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        CheckConstraint(f"role IN ({_ROLE_VALUES})", name="ck_employees_role"),
        CheckConstraint(
            "manager_id IS NULL OR manager_id <> id",
            name="ck_employees_not_own_manager",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(
        String(10), nullable=False, default=Role.EMPLOYEE.value
    )
    manager_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("employees.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )

    manager: Mapped[Optional["Employee"]] = relationship(
        "Employee",
        remote_side="Employee.id",
        back_populates="reports",
    )
    # passive_deletes leaves children alone so the database's RESTRICT fires
    # instead of SQLAlchemy silently nulling manager_id on every report.
    reports: Mapped[list["Employee"]] = relationship(
        "Employee",
        back_populates="manager",
        passive_deletes=True,
    )


class LeaveType(Base):
    __tablename__ = "leave_types"
    __table_args__ = (
        CheckConstraint(
            "yearly_allowance >= 0", name="ck_leave_types_allowance_non_negative"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    yearly_allowance: Mapped[int] = mapped_column(Integer, nullable=False)


class LeaveBalance(Base):
    __tablename__ = "leave_balances"
    __table_args__ = (
        UniqueConstraint(
            "employee_id",
            "leave_type_id",
            "year",
            name="uq_leave_balances_employee_type_year",
        ),
        CheckConstraint(
            "used_days >= 0", name="ck_leave_balances_used_non_negative"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False
    )
    leave_type_id: Mapped[int] = mapped_column(
        ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    allowance: Mapped[int] = mapped_column(Integer, nullable=False)
    used_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    employee: Mapped["Employee"] = relationship()
    leave_type: Mapped["LeaveType"] = relationship()

    @property
    def remaining(self) -> int:
        return self.allowance - self.used_days


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    __table_args__ = (
        CheckConstraint(
            "end_date >= start_date", name="ck_leave_requests_dates_ordered"
        ),
        CheckConstraint(
            "total_working_days > 0",
            name="ck_leave_requests_working_days_positive",
        ),
        CheckConstraint(
            f"status IN ({_STATUS_VALUES})", name="ck_leave_requests_status"
        ),
        Index(
            "ix_leave_requests_employee_status_dates",
            "employee_id",
            "status",
            "start_date",
            "end_date",
        ),
        Index("ix_leave_requests_status", "status"),
        Index("ix_leave_requests_leave_type", "leave_type_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False
    )
    leave_type_id: Mapped[int] = mapped_column(
        ForeignKey("leave_types.id", ondelete="RESTRICT"), nullable=False
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_working_days: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, default=LeaveStatus.PENDING.value
    )
    decided_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("employees.id", ondelete="RESTRICT"), nullable=True
    )
    decided_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )

    employee: Mapped["Employee"] = relationship(foreign_keys=[employee_id])
    leave_type: Mapped["LeaveType"] = relationship()
    decided_by_employee: Mapped[Optional["Employee"]] = relationship(
        foreign_keys=[decided_by]
    )
    days: Mapped[list["LeaveRequestDay"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
        order_by="LeaveRequestDay.year",
    )

    @property
    def working_days_by_year(self) -> dict[int, int]:
        return {day.year: day.working_days for day in self.days}


class LeaveRequestDay(Base):
    """Working days contributed by one calendar year of a leave request."""

    __tablename__ = "leave_request_days"
    __table_args__ = (
        UniqueConstraint(
            "leave_request_id", "year", name="uq_leave_request_days_request_year"
        ),
        CheckConstraint(
            "working_days > 0", name="ck_leave_request_days_positive"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    leave_request_id: Mapped[int] = mapped_column(
        ForeignKey("leave_requests.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    working_days: Mapped[int] = mapped_column(Integer, nullable=False)

    request: Mapped["LeaveRequest"] = relationship(back_populates="days")


class Holiday(Base):
    __tablename__ = "holidays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
