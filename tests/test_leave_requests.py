"""Stage 5: leave-request creation and editing.

Approval, rejection and cancellation are Stage 6 and are not tested here.
Every 409/422 asserts the specific ``code``, not just the status.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.models import LeaveBalance, LeaveRequest, LeaveType


@pytest.fixture
def scenario(db: Session, make_employee, make_leave_type):
    """A director, a manager reporting to them, the manager's report, and a stranger.

    Everyone except ``bob`` has a manager of their own, so they may file. ``bob``
    deliberately has none, which makes him both the unrelated caller and the
    no-manager case.
    """
    director = make_employee("Director", email="director@example.com", role=Role.HR)
    manager = make_employee(
        "Manager", email="manager@example.com", role=Role.MANAGER, manager=director
    )
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    bob = make_employee("Bob", email="bob@example.com")
    leave_type = make_leave_type("annual", 20)
    return {
        "director": director,
        "manager": manager,
        "alice": alice,
        "bob": bob,
        "type": leave_type,
    }


def _body(leave_type: LeaveType, start: str, end: str, **extra) -> dict:
    return {
        "leave_type_id": leave_type.id,
        "start_date": start,
        "end_date": end,
        **extra,
    }


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #
def test_create_returns_201_with_the_breakdown(
    client: TestClient, auth, scenario
) -> None:
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["employee_id"] == scenario["alice"].id
    assert body["total_working_days"] == 5
    assert body["working_days_by_year"] == {"2026": 5}
    assert body["decided_by"] is None


def test_create_persists_the_per_year_rows(client, auth, scenario, db) -> None:
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-12-31", "2027-01-05"),
    )

    request = db.query(LeaveRequest).one()
    assert request.working_days_by_year == {2026: 1, 2027: 3}


def test_create_without_identity_is_401(client, scenario) -> None:
    response = client.post(
        "/leave-requests",
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_IDENTITY"


def test_create_without_a_manager_is_refused(client, auth, make_employee, make_leave_type) -> None:
    nomgr = make_employee("No Manager", email="nomgr@example.com")
    leave_type = make_leave_type()

    response = client.post(
        "/leave-requests",
        headers=auth(nomgr),
        json=_body(leave_type, "2026-03-09", "2026-03-13"),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "NO_MANAGER_ASSIGNED"


def test_create_with_an_unknown_leave_type_is_404(client, auth, scenario) -> None:
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json={"leave_type_id": 999, "start_date": "2026-03-09", "end_date": "2026-03-10"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_create_with_reversed_dates_is_422_not_500(client, auth, scenario) -> None:
    """Pins the ``app/errors.py`` fix: a model_validator failure is a 422."""
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-10", "2026-03-09"),
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["detail"][0]["type"] == "value_error"


def test_create_spanning_only_a_weekend_is_refused(client, auth, scenario) -> None:
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-14", "2026-03-15"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "NO_WORKING_DAYS"


def test_create_spanning_only_holidays_is_refused(client, auth, scenario, make_holiday) -> None:
    make_holiday(date(2026, 3, 16), "Holiday")
    make_holiday(date(2026, 3, 17), "Holiday")

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-16", "2026-03-17"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "NO_WORKING_DAYS"


def test_holidays_are_excluded_from_the_count(client, auth, scenario, make_holiday) -> None:
    make_holiday(date(2026, 3, 11), "Founders Day")  # Wednesday

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )

    assert response.status_code == 201
    assert response.json()["total_working_days"] == 4


def test_cross_year_request_is_split_and_correct(client, auth, scenario, make_holiday) -> None:
    """The canonical example: 2026-12-31 to 2027-01-05, 2027-01-01 a holiday."""
    make_holiday(date(2027, 1, 1), "New Year")

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-12-31", "2027-01-05"),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["total_working_days"] == 3
    assert body["working_days_by_year"] == {"2026": 1, "2027": 2}


# --------------------------------------------------------------------------- #
# Overlap
# --------------------------------------------------------------------------- #
def test_overlapping_request_is_refused_with_409(client, auth, scenario) -> None:
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-12", "2026-03-16"),
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "LEAVE_OVERLAP"
    assert "2026-03-09" in body["detail"]


def test_adjacent_request_does_not_overlap(client, auth, scenario) -> None:
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-16", "2026-03-17"),
    )
    assert response.status_code == 201


def test_another_employees_leave_does_not_block(client, auth, scenario) -> None:
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["manager"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    assert response.status_code == 201


@pytest.mark.parametrize(
    "status", [LeaveStatus.REJECTED, LeaveStatus.CANCELLED]
)
def test_decided_away_requests_do_not_block(
    client, auth, scenario, make_request, status
) -> None:
    make_request(
        scenario["alice"],
        scenario["type"],
        date(2026, 3, 9),
        date(2026, 3, 13),
        status=status,
    )

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )
    assert response.status_code == 201


def test_approved_leave_still_blocks(client, auth, scenario, make_request) -> None:
    make_request(
        scenario["alice"],
        scenario["type"],
        date(2026, 3, 9),
        date(2026, 3, 13),
        status=LeaveStatus.APPROVED,
    )
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-12", "2026-03-16"),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "LEAVE_OVERLAP"


# --------------------------------------------------------------------------- #
# Balance
# --------------------------------------------------------------------------- #
def test_over_balance_is_refused(client, auth, scenario, make_leave_type) -> None:
    small = make_leave_type("casual", 2)
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(small, "2026-03-09", "2026-03-13"),  # 5 days
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "INSUFFICIENT_BALANCE"
    assert "5" in body["detail"] and "2" in body["detail"]


def test_balance_is_not_deducted_at_creation(client, auth, scenario, db) -> None:
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),
    )

    assert db.query(LeaveBalance).count() == 0


def test_a_stored_balance_is_honoured(client, auth, scenario, make_balance) -> None:
    make_balance(scenario["alice"], scenario["type"], 2026, allowance=10, used_days=8)

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-09", "2026-03-13"),  # 5 days, 2 left
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INSUFFICIENT_BALANCE"


def test_each_year_of_a_cross_year_request_is_checked(client, auth, scenario, make_balance, make_holiday) -> None:
    make_holiday(date(2027, 1, 1), "New Year")
    make_balance(scenario["alice"], scenario["type"], 2026, allowance=20)
    # 2027 has only one day left, but the request needs two.
    make_balance(scenario["alice"], scenario["type"], 2027, allowance=1)

    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-12-31", "2027-01-05"),
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "INSUFFICIENT_BALANCE"
    assert "2027" in body["detail"]


# --------------------------------------------------------------------------- #
# Editing
# --------------------------------------------------------------------------- #
def _create(client, auth, scenario, start="2026-03-09", end="2026-03-13") -> int:
    response = client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], start, end),
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_owner_can_change_the_reason(client, auth, scenario) -> None:
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"reason": "Family trip"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reason"] == "Family trip"
    assert body["total_working_days"] == 5


def test_shrinking_the_range_recomputes_the_breakdown(client, auth, scenario) -> None:
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"end_date": "2026-03-11"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total_working_days"] == 3
    assert body["working_days_by_year"] == {"2026": 3}


def test_growing_a_range_into_an_overlap_is_refused(client, auth, scenario) -> None:
    request_id = _create(client, auth, scenario)
    client.post(
        "/leave-requests",
        headers=auth(scenario["alice"]),
        json=_body(scenario["type"], "2026-03-16", "2026-03-17"),
    )

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"end_date": "2026-03-16"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "LEAVE_OVERLAP"


def test_a_request_does_not_overlap_itself(client, auth, scenario) -> None:
    """The edited row is excluded from the overlap query."""
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"end_date": "2026-03-12"},
    )

    assert response.status_code == 200


def test_patch_of_one_date_that_reverses_the_range_is_409(client, auth, scenario) -> None:
    """The schema only sees both dates when both are sent."""
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"start_date": "2026-03-20"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_DATE_RANGE"


def test_patch_can_change_the_leave_type(client, auth, scenario, make_leave_type) -> None:
    sick = make_leave_type("sick", 10)
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"leave_type_id": sick.id},
    )

    assert response.status_code == 200
    assert response.json()["leave_type_id"] == sick.id


def test_patch_to_an_over_balance_leave_type_is_refused(client, auth, scenario, make_leave_type) -> None:
    small = make_leave_type("casual", 2)
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={"leave_type_id": small.id},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INSUFFICIENT_BALANCE"


def test_another_employee_cannot_edit(client, auth, scenario) -> None:
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["bob"]),
        json={"reason": "hijacked"},
    )

    # Bob is outside the request owner's scope, so the request is reported absent.
    assert response.status_code == 404


def test_a_manager_cannot_edit_their_reports_request(client, auth, scenario) -> None:
    """The manager can see the request, so this is a 403 rather than a 404."""
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["manager"]),
        json={"reason": "changed by manager"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_an_unknown_request_is_404(client, auth, scenario) -> None:
    response = client.patch(
        "/leave-requests/9999",
        headers=auth(scenario["alice"]),
        json={"reason": "x"},
    )
    assert response.status_code == 404


def test_an_empty_patch_is_400(client, auth, scenario) -> None:
    request_id = _create(client, auth, scenario)

    response = client.patch(
        f"/leave-requests/{request_id}",
        headers=auth(scenario["alice"]),
        json={},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "EMPTY_UPDATE"


@pytest.mark.parametrize("status", [LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED])
def test_a_decided_request_cannot_be_edited(client, auth, scenario, make_request, status) -> None:
    request = make_request(
        scenario["alice"],
        scenario["type"],
        date(2026, 3, 9),
        date(2026, 3, 13),
        status=status,
    )

    response = client.patch(
        f"/leave-requests/{request.id}",
        headers=auth(scenario["alice"]),
        json={"reason": "too late"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NOT_PENDING"
