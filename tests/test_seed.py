"""Stage 2: the seed script produces a usable demo dataset and is idempotent."""

from __future__ import annotations

from sqlalchemy import func, select

from app.enums import Role
from app.models import Employee, Holiday, LeaveType
from scripts.seed import HOLIDAYS, LEAVE_TYPES, seed


def test_seed_creates_employees_types_and_holidays(db) -> None:
    seed(db)

    assert db.scalar(select(func.count()).select_from(Employee)) == 5
    assert db.scalar(select(func.count()).select_from(LeaveType)) == 3
    assert db.scalar(select(func.count()).select_from(Holiday)) == len(HOLIDAYS)

    hr = db.scalar(select(Employee).where(Employee.email == "hr@example.com"))
    assert hr is not None and hr.role == Role.HR.value

    alice = db.scalar(select(Employee).where(Employee.email == "alice@example.com"))
    manager = db.scalar(
        select(Employee).where(Employee.email == "manager@example.com")
    )
    assert alice is not None and manager is not None
    assert alice.manager_id == manager.id


def test_seed_leaves_one_employee_without_a_manager(db) -> None:
    seed(db)
    orphan = db.scalar(select(Employee).where(Employee.email == "nomgr@example.com"))
    assert orphan is not None
    assert orphan.manager_id is None


def test_seed_allowances_match_the_table(db) -> None:
    seed(db)
    stored = {
        row.name: row.yearly_allowance
        for row in db.scalars(select(LeaveType)).all()
    }
    assert stored == dict(LEAVE_TYPES)


def test_seed_is_idempotent(db) -> None:
    seed(db)
    seed(db)

    assert db.scalar(select(func.count()).select_from(Employee)) == 5
    assert db.scalar(select(func.count()).select_from(LeaveType)) == 3
    assert db.scalar(select(func.count()).select_from(Holiday)) == len(HOLIDAYS)


def test_seed_does_not_overwrite_existing_allowance(db) -> None:
    db.add(LeaveType(name="annual", yearly_allowance=99))
    db.commit()

    seed(db)

    annual = db.scalar(select(LeaveType).where(LeaveType.name == "annual"))
    assert annual is not None
    assert annual.yearly_allowance == 99
