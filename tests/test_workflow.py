"""Stage 6: approval, rejection and cancellation.

The acceptance checks live here: a non-manager gets 403, an over-balance
approval rolls back, and a decided request cannot be decided again. True
concurrency (two threads) is Stage 7; the conditional-update gate that makes it
safe is exercised here through the double-decision path.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.models import LeaveBalance, LeaveRequest


def _future(days: int = 30) -> date:
    """A weekday far enough ahead that cancellation is allowed."""
    candidate = date.today() + timedelta(days=days)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


@pytest.fixture
def staff(db: Session, make_employee, make_leave_type):
    """A manager, their report Alice, a skip-level report, and an unrelated HR user.

    ``hr`` is deliberately *not* Alice's manager: HR is not a fallback approver.
    """
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)
    manager = make_employee("Marco", email="manager@example.com", role=Role.MANAGER)
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    skip = make_employee("Sam", email="sam@example.com", manager=alice)
    leave_type = make_leave_type("annual", 20)
    return {
        "hr": hr,
        "manager": manager,
        "alice": alice,
        "skip": skip,
        "type": leave_type,
    }


def _file(client, auth, employee, leave_type, start: date, days: int = 5) -> int:
    end = start
    working = 0
    while working < days:
        if end.weekday() < 5:
            working += 1
        if working < days:
            end += timedelta(days=1)
    response = client.post(
        "/leave-requests",
        headers=auth(employee),
        json={
            "leave_type_id": leave_type.id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        },
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


# --------------------------------------------------------------------------- #
# Approval
# --------------------------------------------------------------------------- #
def test_direct_manager_can_approve(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"])
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["decided_by"] == staff["manager"].id
    assert body["decided_at"] is not None


def test_approval_deducts_the_working_days(client, auth, staff, db) -> None:
    start = _future()
    request_id = _file(client, auth, staff["alice"], staff["type"], start, days=5)

    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    balance = db.query(LeaveBalance).one()
    assert balance.year == start.year
    assert balance.allowance == 20
    assert balance.used_days == 5


def test_approval_creates_the_balance_row_from_the_type_allowance(
    client, auth, staff, db
) -> None:
    assert db.query(LeaveBalance).count() == 0
    request_id = _file(client, auth, staff["alice"], staff["type"], _future(), days=3)

    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    balance = db.query(LeaveBalance).one()
    assert (balance.allowance, balance.used_days) == (20, 3)


def test_approval_of_a_cross_year_request_deducts_from_both_years(
    client, auth, staff, db
) -> None:
    response = client.post(
        "/leave-requests",
        headers=auth(staff["alice"]),
        json={
            "leave_type_id": staff["type"].id,
            "start_date": "2026-12-31",
            "end_date": "2027-01-05",
        },
    )
    request_id = response.json()["id"]

    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    balances = {(b.year, b.used_days) for b in db.query(LeaveBalance).all()}
    assert balances == {(2026, 1), (2027, 3)}


def test_the_employee_cannot_approve_their_own_request(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["alice"])
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_hr_is_not_a_fallback_approver(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["hr"])
    )

    # HR sees every employee, so the scope check passes; the refusal is the
    # manager-relationship check, which is exactly the point.
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_a_skip_level_manager_cannot_approve(client, auth, staff) -> None:
    """Sam can see Alice (his manager) only if scoped; he may never decide for her."""
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["skip"])
    )

    assert response.status_code == 404


def test_an_unrelated_employee_gets_404(client, auth, staff, make_employee) -> None:
    outsider = make_employee("Outsider", email="outsider@example.com")
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(outsider)
    )

    assert response.status_code == 404


def test_an_unknown_request_is_404(client, auth, staff) -> None:
    response = client.post(
        "/leave-requests/9999/approve", headers=auth(staff["manager"])
    )
    assert response.status_code == 404


def test_approving_a_rejected_request_is_409(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())
    client.post(f"/leave-requests/{request_id}/reject", headers=auth(staff["manager"]))

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"])
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NOT_PENDING"


def test_a_second_approval_is_refused(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())
    first = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"])
    )
    second = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"])
    )

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["code"] == "NOT_PENDING"


def test_a_second_approval_does_not_deduct_twice(client, auth, staff, db) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future(), days=4)
    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))
    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    assert db.query(LeaveBalance).one().used_days == 4


def test_approval_with_insufficient_balance_rolls_back(
    client, auth, staff, db
) -> None:
    """Balance is re-checked at approval; a shortfall leaves the request PENDING."""
    start = _future()
    request_id = _file(client, auth, staff["alice"], staff["type"], start, days=5)

    # Something consumed the year's balance after the request was filed.
    db.add(
        LeaveBalance(
            employee_id=staff["alice"].id,
            leave_type_id=staff["type"].id,
            year=start.year,
            allowance=2,
            used_days=0,
        )
    )
    db.commit()

    response = client.post(
        f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"])
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INSUFFICIENT_BALANCE"
    db.expire_all()
    assert db.get(LeaveRequest, request_id).status == LeaveStatus.PENDING.value
    assert db.query(LeaveBalance).one().used_days == 0


def test_approval_uses_the_stored_breakdown_not_a_recomputation(
    client, auth, staff, db, make_holiday
) -> None:
    """A holiday added after filing must not change what an approved request costs."""
    start = _future()
    request_id = _file(client, auth, staff["alice"], staff["type"], start, days=5)

    # Add a holiday inside the already-filed range.
    make_holiday(start + timedelta(days=1), "Late holiday")

    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    assert db.query(LeaveBalance).one().used_days == 5


# --------------------------------------------------------------------------- #
# Rejection
# --------------------------------------------------------------------------- #
def test_direct_manager_can_reject(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/reject", headers=auth(staff["manager"])
    )

    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"


def test_rejection_does_not_touch_the_balance(client, auth, staff, db) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    client.post(f"/leave-requests/{request_id}/reject", headers=auth(staff["manager"]))

    assert db.query(LeaveBalance).count() == 0


def test_rejection_by_a_non_manager_is_403(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/reject", headers=auth(staff["alice"])
    )

    assert response.status_code == 403


def test_rejecting_an_approved_request_is_409(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())
    client.post(f"/leave-requests/{request_id}/approve", headers=auth(staff["manager"]))

    response = client.post(
        f"/leave-requests/{request_id}/reject", headers=auth(staff["manager"])
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NOT_PENDING"


# --------------------------------------------------------------------------- #
# Cancellation
# --------------------------------------------------------------------------- #
def test_owner_can_cancel_a_future_pending_request(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/cancel", headers=auth(staff["alice"])
    )

    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"


def test_cancellation_does_not_touch_the_balance(client, auth, staff, db) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    client.post(f"/leave-requests/{request_id}/cancel", headers=auth(staff["alice"]))

    assert db.query(LeaveBalance).count() == 0


def test_a_manager_cannot_cancel_their_reports_request(client, auth, staff) -> None:
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/cancel", headers=auth(staff["manager"])
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_an_unrelated_employee_cannot_cancel(client, auth, staff, make_employee) -> None:
    outsider = make_employee("Outsider", email="outsider@example.com")
    request_id = _file(client, auth, staff["alice"], staff["type"], _future())

    response = client.post(
        f"/leave-requests/{request_id}/cancel", headers=auth(outsider)
    )

    assert response.status_code == 404


def test_a_started_request_cannot_be_cancelled(client, auth, staff, make_request) -> None:
    request = make_request(
        staff["alice"], staff["type"], date.today(), date.today() + timedelta(days=2)
    )

    response = client.post(
        f"/leave-requests/{request.id}/cancel", headers=auth(staff["alice"])
    )

    assert response.status_code == 409
    assert response.json()["code"] == "CANNOT_CANCEL_STARTED"


@pytest.mark.parametrize(
    "status", [LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED]
)
def test_a_decided_request_cannot_be_cancelled(client, auth, staff, make_request, status) -> None:
    request = make_request(
        staff["alice"], staff["type"], _future(), _future(32), status=status
    )

    response = client.post(
        f"/leave-requests/{request.id}/cancel", headers=auth(staff["alice"])
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NOT_PENDING"


def test_a_cancelled_request_frees_the_dates(client, auth, staff) -> None:
    """Cancelling releases the calendar: the same range can be filed again."""
    start = _future()
    request_id = _file(client, auth, staff["alice"], staff["type"], start, days=5)
    client.post(f"/leave-requests/{request_id}/cancel", headers=auth(staff["alice"]))

    response = client.post(
        "/leave-requests",
        headers=auth(staff["alice"]),
        json={
            "leave_type_id": staff["type"].id,
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=4)).isoformat(),
        },
    )

    assert response.status_code == 201


def test_cancelled_leave_can_be_re_filed_and_approved(client, auth, staff, db) -> None:
    start = _future()
    first = _file(client, auth, staff["alice"], staff["type"], start, days=2)
    client.post(f"/leave-requests/{first}/cancel", headers=auth(staff["alice"]))

    second = _file(client, auth, staff["alice"], staff["type"], start, days=2)
    response = client.post(
        f"/leave-requests/{second}/approve", headers=auth(staff["manager"])
    )

    assert response.status_code == 200
    assert db.query(LeaveBalance).one().used_days == 2
