"""Stage 5: the leave-request rules, tested without HTTP.

The endpoint tests in ``test_leave_requests.py`` exercise these through the
client. These call the service directly, so a rule cannot pass only because a
router happened to short-circuit first.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.errors import ConflictError, UnprocessableError
from app.services import leave_requests as service


@pytest.fixture
def staff(db: Session, make_employee, make_leave_type):
    boss = make_employee("Boss", email="boss@example.com", role=Role.MANAGER)
    worker = make_employee("Worker", email="worker@example.com", manager=boss)
    loner = make_employee("Loner", email="loner@example.com")
    leave_type = make_leave_type("annual", 20)
    return {"boss": boss, "worker": worker, "loner": loner, "type": leave_type}


def test_ensure_has_manager_accepts_a_report(staff) -> None:
    service.ensure_has_manager(staff["worker"])  # does not raise


def test_ensure_has_manager_rejects_an_unassigned_employee(staff) -> None:
    with pytest.raises(UnprocessableError) as caught:
        service.ensure_has_manager(staff["loner"])
    assert caught.value.code == "NO_MANAGER_ASSIGNED"


def test_holiday_dates_reads_the_table(db, staff, make_holiday) -> None:
    make_holiday(date(2026, 12, 25), "Christmas")
    make_holiday(date(2027, 1, 1), "New Year")
    assert service.holiday_dates(db) == {date(2026, 12, 25), date(2027, 1, 1)}


def test_working_day_breakdown_rejects_an_empty_range(db, staff) -> None:
    with pytest.raises(UnprocessableError) as caught:
        service.working_day_breakdown(db, date(2026, 3, 14), date(2026, 3, 15))
    assert caught.value.code == "NO_WORKING_DAYS"


def test_working_day_breakdown_returns_sorted_years(db, staff) -> None:
    breakdown = service.working_day_breakdown(
        db, date(2026, 12, 31), date(2027, 1, 5)
    )
    assert list(breakdown) == [2026, 2027]


def test_ensure_no_overlap_ignores_the_excluded_request(db, staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], date(2026, 3, 9), date(2026, 3, 13)
    )

    # Without the exclusion the range collides with itself.
    with pytest.raises(ConflictError):
        service.ensure_no_overlap(
            db,
            employee_id=staff["worker"].id,
            start_date=date(2026, 3, 9),
            end_date=date(2026, 3, 13),
        )

    service.ensure_no_overlap(
        db,
        employee_id=staff["worker"].id,
        start_date=date(2026, 3, 9),
        end_date=date(2026, 3, 13),
        exclude_request_id=request.id,
    )


@pytest.mark.parametrize("status", [LeaveStatus.PENDING, LeaveStatus.APPROVED])
def test_blocking_statuses_conflict(db, staff, make_request, status) -> None:
    make_request(
        staff["worker"], staff["type"], date(2026, 3, 9), date(2026, 3, 13), status=status
    )

    with pytest.raises(ConflictError) as caught:
        service.ensure_no_overlap(
            db,
            employee_id=staff["worker"].id,
            start_date=date(2026, 3, 12),
            end_date=date(2026, 3, 16),
        )
    assert caught.value.code == "LEAVE_OVERLAP"


def test_balance_falls_back_to_the_type_allowance(db, staff) -> None:
    service.ensure_balance_available(
        db,
        employee_id=staff["worker"].id,
        leave_type=staff["type"],
        breakdown={2026: 20},
    )

    with pytest.raises(ConflictError) as caught:
        service.ensure_balance_available(
            db,
            employee_id=staff["worker"].id,
            leave_type=staff["type"],
            breakdown={2026: 21},
        )
    assert caught.value.code == "INSUFFICIENT_BALANCE"


def test_balance_accounts_for_days_already_used(db, staff, make_balance) -> None:
    make_balance(
        staff["worker"], staff["type"], 2026, allowance=20, used_days=18
    )

    with pytest.raises(ConflictError):
        service.ensure_balance_available(
            db,
            employee_id=staff["worker"].id,
            leave_type=staff["type"],
            breakdown={2026: 3},
        )


def test_attach_breakdown_sets_the_total_to_the_sum(db, staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], date(2026, 3, 9), date(2026, 3, 13)
    )

    service.attach_breakdown(request, {2026: 1, 2027: 2})
    db.flush()

    assert request.total_working_days == 3
    assert request.working_days_by_year == {2026: 1, 2027: 2}


def test_attach_breakdown_can_drop_a_year(db, staff, make_request) -> None:
    """A PATCH that shortens a cross-year request removes the second year's row."""
    request = make_request(
        staff["worker"],
        staff["type"],
        date(2026, 12, 31),
        date(2027, 1, 5),
        working_days={2026: 1, 2027: 3},
    )

    service.attach_breakdown(request, {2026: 2})
    db.flush()
    db.expire(request, ["days"])

    assert request.working_days_by_year == {2026: 2}
    assert request.total_working_days == 2
