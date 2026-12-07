"""Stage 4: employee CRUD, role guard, deletion guards, and list scope."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.enums import LeaveStatus, Role
from app.models import LeaveBalance


@pytest.fixture
def team(make_employee):
    """HR, a manager with two reports, and an employee with no manager."""
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)
    manager = make_employee("Marco", email="manager@example.com", role=Role.MANAGER)
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    bob = make_employee("Bob", email="bob@example.com", manager=manager)
    nora = make_employee("Nora", email="nora@example.com")
    return SimpleNamespace(hr=hr, manager=manager, alice=alice, bob=bob, nora=nora)


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def test_hr_creates_an_employee(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "New Hire", "email": "new@example.com"},
        headers=auth(team.hr),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "New Hire"
    assert body["role"] == "employee"
    assert body["manager_id"] is None


@pytest.mark.parametrize("member", ["manager", "alice"])
def test_non_hr_cannot_create_an_employee(
    client: TestClient, team, auth, member: str
) -> None:
    response = client.post(
        "/employees",
        json={"name": "Nope", "email": "nope@example.com"},
        headers=auth(getattr(team, member)),
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_missing_identity_beats_an_invalid_body(client: TestClient) -> None:
    """Identity is resolved before the body, so a bad body still yields 401."""
    response = client.post("/employees", json={"name": ""})

    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_IDENTITY"


def test_unknown_body_field_is_rejected(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "X", "email": "x@example.com", "salary": 10},
        headers=auth(team.hr),
    )

    assert response.status_code == 422


def test_invalid_role_is_rejected(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "X", "email": "x@example.com", "role": "admin"},
        headers=auth(team.hr),
    )

    assert response.status_code == 422


def test_email_is_stored_lowercased(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "Case", "email": "MiXeD@Example.COM"},
        headers=auth(team.hr),
    )

    assert response.status_code == 201
    assert response.json()["email"] == "mixed@example.com"


def test_duplicate_email_is_409(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "Dupe", "email": "alice@example.com"},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_IN_USE"


def test_duplicate_email_differing_only_in_case_is_409(
    client: TestClient, team, auth
) -> None:
    response = client.post(
        "/employees",
        json={"name": "Dupe", "email": "ALICE@EXAMPLE.COM"},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_IN_USE"


def test_create_with_unknown_manager_is_400(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "X", "email": "x@example.com", "manager_id": 999999},
        headers=auth(team.hr),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "UNKNOWN_MANAGER"


def test_create_with_a_valid_manager(client: TestClient, team, auth) -> None:
    response = client.post(
        "/employees",
        json={"name": "X", "email": "x@example.com", "manager_id": team.manager.id},
        headers=auth(team.hr),
    )

    assert response.status_code == 201
    assert response.json()["manager_id"] == team.manager.id


# --------------------------------------------------------------------------- #
# List scope
# --------------------------------------------------------------------------- #
def test_hr_lists_everybody(client: TestClient, team, auth) -> None:
    response = client.get("/employees", headers=auth(team.hr))

    assert response.status_code == 200
    body = response.json()
    assert [e["id"] for e in body["items"]] == sorted(
        [team.hr.id, team.manager.id, team.alice.id, team.bob.id, team.nora.id]
    )
    assert body["total"] == 5


def test_manager_lists_self_and_direct_reports(client: TestClient, team, auth) -> None:
    response = client.get("/employees", headers=auth(team.manager))

    assert [e["id"] for e in response.json()["items"]] == sorted(
        [team.manager.id, team.alice.id, team.bob.id]
    )


def test_employee_lists_only_themselves(client: TestClient, team, auth) -> None:
    response = client.get("/employees", headers=auth(team.alice))

    assert [e["id"] for e in response.json()["items"]] == [team.alice.id]


def test_list_requires_identity(client: TestClient) -> None:
    assert client.get("/employees").status_code == 401


# --------------------------------------------------------------------------- #
# Read one
# --------------------------------------------------------------------------- #
def test_read_self(client: TestClient, team, auth) -> None:
    response = client.get(f"/employees/{team.alice.id}", headers=auth(team.alice))

    assert response.status_code == 200
    assert response.json()["email"] == "alice@example.com"


def test_manager_reads_a_direct_report(client: TestClient, team, auth) -> None:
    response = client.get(f"/employees/{team.alice.id}", headers=auth(team.manager))

    assert response.status_code == 200


def test_unrelated_employee_is_404_not_403(client: TestClient, team, auth) -> None:
    response = client.get(f"/employees/{team.nora.id}", headers=auth(team.alice))

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_nonexistent_employee_is_404(client: TestClient, team, auth) -> None:
    assert client.get("/employees/999999", headers=auth(team.hr)).status_code == 404


def test_employee_cannot_read_their_own_manager(client: TestClient, team, auth) -> None:
    """Scope is self + reports, so upward reads are out of scope by design."""
    response = client.get(f"/employees/{team.manager.id}", headers=auth(team.alice))

    assert response.status_code == 404


def test_skip_level_report_is_out_of_scope(
    client: TestClient, make_employee, auth
) -> None:
    grandboss = make_employee("Grace", email="grace@example.com", role=Role.MANAGER)
    boss = make_employee(
        "Marco", email="marco@example.com", role=Role.MANAGER, manager=grandboss
    )
    alice = make_employee("Alice", email="alice@example.com", manager=boss)

    assert client.get(f"/employees/{boss.id}", headers=auth(grandboss)).status_code == 200
    assert client.get(f"/employees/{alice.id}", headers=auth(grandboss)).status_code == 404


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_hr_updates_a_name(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"name": "Alice Chen"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Alice Chen"


def test_empty_update_is_400(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}", json={}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "EMPTY_UPDATE"


def test_explicit_null_for_name_is_400(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}", json={"name": None}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "NULL_FIELD"


def test_explicit_null_for_role_is_400(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}", json={"role": None}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "NULL_FIELD"


def test_null_manager_unassigns(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"manager_id": None},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json()["manager_id"] is None


def test_reassignment_changes_the_manager(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.nora.id}",
        json={"manager_id": team.manager.id},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json()["manager_id"] == team.manager.id


def test_unknown_manager_on_update_is_400(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"manager_id": 999999},
        headers=auth(team.hr),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "UNKNOWN_MANAGER"


def test_self_management_is_400(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"manager_id": team.alice.id},
        headers=auth(team.hr),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_MANAGER"


def test_update_email_to_another_employees_address_is_409(
    client: TestClient, team, auth
) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"email": "bob@example.com"},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_IN_USE"


def test_update_email_to_own_address_is_not_a_conflict(
    client: TestClient, team, auth
) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"email": "ALICE@EXAMPLE.COM"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json()["email"] == "alice@example.com"


def test_non_hr_cannot_update(client: TestClient, team, auth) -> None:
    response = client.patch(
        f"/employees/{team.alice.id}",
        json={"name": "Nope"},
        headers=auth(team.manager),
    )

    assert response.status_code == 403


def test_update_nonexistent_employee_is_404(client: TestClient, team, auth) -> None:
    response = client.patch(
        "/employees/999999", json={"name": "X"}, headers=auth(team.hr)
    )

    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_hr_deletes_an_unencumbered_employee(client: TestClient, team, auth) -> None:
    response = client.delete(f"/employees/{team.nora.id}", headers=auth(team.hr))

    assert response.status_code == 204
    assert (
        client.get(f"/employees/{team.nora.id}", headers=auth(team.hr)).status_code
        == 404
    )


def test_cannot_delete_a_manager(client: TestClient, team, auth) -> None:
    response = client.delete(f"/employees/{team.manager.id}", headers=auth(team.hr))

    assert response.status_code == 409
    assert response.json()["code"] == "EMPLOYEE_IS_MANAGER"


def test_cannot_delete_an_employee_with_their_own_request(
    client: TestClient, team, auth, make_leave_type, make_request
) -> None:
    leave_type = make_leave_type()
    make_request(team.nora, leave_type, date(2026, 3, 2), date(2026, 3, 2))

    response = client.delete(f"/employees/{team.nora.id}", headers=auth(team.hr))

    assert response.status_code == 409
    assert response.json()["code"] == "EMPLOYEE_HAS_LEAVE_RECORDS"


def test_cannot_delete_an_approver(
    client: TestClient, team, auth, make_leave_type, make_request, db
) -> None:
    """The approver's foreign key is RESTRICT, so this must not reach the DB."""
    leave_type = make_leave_type()
    request = make_request(
        team.nora, leave_type, date(2026, 3, 2), date(2026, 3, 2)
    )
    request.decided_by = team.manager.id
    request.status = LeaveStatus.APPROVED.value
    db.commit()

    response = client.delete(f"/employees/{team.manager.id}", headers=auth(team.hr))

    # The manager also has reports, and that check runs first.
    assert response.status_code == 409
    assert response.json()["code"] == "EMPLOYEE_IS_MANAGER"


def test_approver_without_reports_is_blocked_by_leave_records(
    client: TestClient, team, auth, make_leave_type, make_request, db
) -> None:
    leave_type = make_leave_type()
    request = make_request(
        team.nora, leave_type, date(2026, 3, 2), date(2026, 3, 2)
    )
    request.decided_by = team.alice.id
    db.commit()

    response = client.delete(f"/employees/{team.alice.id}", headers=auth(team.hr))

    assert response.status_code == 409
    assert response.json()["code"] == "EMPLOYEE_HAS_LEAVE_RECORDS"


def test_deleting_an_employee_cascades_balances(
    client: TestClient, team, auth, make_leave_type, make_balance, db
) -> None:
    leave_type = make_leave_type()
    make_balance(team.nora, leave_type, 2026)

    response = client.delete(f"/employees/{team.nora.id}", headers=auth(team.hr))

    assert response.status_code == 204
    remaining = db.scalars(
        select(LeaveBalance).where(LeaveBalance.employee_id == team.nora.id)
    ).all()
    assert remaining == []


def test_non_hr_cannot_delete(client: TestClient, team, auth) -> None:
    response = client.delete(f"/employees/{team.nora.id}", headers=auth(team.manager))

    assert response.status_code == 403


def test_delete_nonexistent_employee_is_404(client: TestClient, team, auth) -> None:
    assert client.delete("/employees/999999", headers=auth(team.hr)).status_code == 404
