"""Create a small, realistic dataset for local use and demos.

Employee creation is HR-only in the API, so the very first HR user cannot be
created through HTTP. Seeding inserts the bootstrap rows directly through the
ORM instead of adding a "first user is admin" runtime endpoint.

Usage:
    python -m scripts.seed            # uses DATABASE_URL or ./leaveflow.db
    python -m scripts.seed --reset    # delete the database file first

The script is idempotent: existing rows are looked up by natural key
(employee email, leave-type name, holiday date) and left alone.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Base, make_engine, make_session_factory
from app.enums import Role
from app.models import Employee, Holiday, LeaveType

LEAVE_TYPES = [
    ("annual", 20),
    ("sick", 10),
    ("casual", 7),
]

HOLIDAYS = [
    (date(2026, 1, 1), "New Year's Day"),
    (date(2026, 12, 25), "Christmas Day"),
    (date(2027, 1, 1), "New Year's Day"),
]


def seed(db: Session) -> None:
    """Insert the demo dataset. Safe to run more than once."""

    def employee(
        email: str, name: str, role: Role, manager: Employee | None = None
    ) -> Employee:
        found = db.scalar(select(Employee).where(Employee.email == email))
        if found is not None:
            return found
        row = Employee(
            name=name,
            email=email,
            role=role.value,
            manager_id=manager.id if manager else None,
        )
        db.add(row)
        db.flush()
        return row

    hr = employee("hr@example.com", "Harriet Okafor", Role.HR)
    manager = employee("manager@example.com", "Marco Silva", Role.MANAGER)
    employee("alice@example.com", "Alice Chen", Role.EMPLOYEE, manager)
    employee("bob@example.com", "Bob Ramirez", Role.EMPLOYEE, manager)
    # Intentionally without a manager, to exercise the NO_MANAGER_ASSIGNED rule.
    employee("nomgr@example.com", "Nora Unassigned", Role.EMPLOYEE)

    for name, allowance in LEAVE_TYPES:
        if db.scalar(select(LeaveType).where(LeaveType.name == name)) is None:
            db.add(LeaveType(name=name, yearly_allowance=allowance))

    for holiday_date, holiday_name in HOLIDAYS:
        if db.scalar(select(Holiday).where(Holiday.date == holiday_date)) is None:
            db.add(Holiday(date=holiday_date, name=holiday_name))

    db.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the LeaveFlow database.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete the SQLite file before seeding (destroys all data)",
    )
    args = parser.parse_args(argv)

    settings = Settings.load()
    if args.reset and settings.database_url.startswith("sqlite:///"):
        path = Path(settings.database_url.removeprefix("sqlite:///"))
        if path.exists():
            path.unlink()
            print(f"Deleted {path}", file=sys.stderr)

    engine = make_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        seed(db)
    engine.dispose()

    print(f"Seeded {settings.database_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
