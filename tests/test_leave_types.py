"""Stage 4: leave-type CRUD, duplicate names, and reference guards."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.enums import Role


@pytest.fixture
def team(make_employee):
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)
    alice = make_employee("Alice", email="alice@example.com")
    return SimpleNamespace(hr=hr, alice=alice)


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def test_hr_creates_a_leave_type(client: TestClient, team, auth) -> None:
    response = client.post(
        "/leave-types",
        json={"name": "annual", "yearly_allowance": 20},
        headers=auth(team.hr),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "annual"
    assert body["yearly_allowance"] == 20
    assert isinstance(body["id"], int)


def test_non_hr_cannot_create_a_leave_type(client: TestClient, team, auth) -> None:
    response = client.post(
        "/leave-types",
        json={"name": "annual", "yearly_allowance": 20},
        headers=auth(team.alice),
    )

    assert response.status_code == 403


def test_duplicate_name_is_409(client: TestClient, team, auth, make_leave_type) -> None:
    make_leave_type("annual", 20)

    response = client.post(
        "/leave-types",
        json={"name": "annual", "yearly_allowance": 10},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NAME_IN_USE"


def test_negative_allowance_is_rejected(client: TestClient, team, auth) -> None:
    response = client.post(
        "/leave-types",
        json={"name": "annual", "yearly_allowance": -1},
        headers=auth(team.hr),
    )

    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def test_employee_may_list_leave_types(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)
    make_leave_type("sick", 10)

    response = client.get("/leave-types", headers=auth(team.alice))

    assert response.status_code == 200
    assert [t["name"] for t in response.json()["items"]] == ["annual", "sick"]


def test_list_requires_identity(client: TestClient) -> None:
    assert client.get("/leave-types").status_code == 401


def test_read_one_leave_type(client: TestClient, team, auth, make_leave_type) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.get(f"/leave-types/{leave_type.id}", headers=auth(team.alice))

    assert response.status_code == 200
    assert response.json()["yearly_allowance"] == 20


def test_unknown_leave_type_is_404(client: TestClient, team, auth) -> None:
    assert client.get("/leave-types/999999", headers=auth(team.hr)).status_code == 404


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_hr_renames_a_leave_type(
    client: TestClient, team, auth, make_leave_type
) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.patch(
        f"/leave-types/{leave_type.id}",
        json={"name": "holiday"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json()["name"] == "holiday"


def test_renaming_to_its_own_name_is_not_a_conflict(
    client: TestClient, team, auth, make_leave_type
) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.patch(
        f"/leave-types/{leave_type.id}",
        json={"name": "annual"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200


def test_empty_update_is_400(client: TestClient, team, auth, make_leave_type) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.patch(
        f"/leave-types/{leave_type.id}", json={}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "EMPTY_UPDATE"


def test_null_allowance_is_400(client: TestClient, team, auth, make_leave_type) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.patch(
        f"/leave-types/{leave_type.id}",
        json={"yearly_allowance": None},
        headers=auth(team.hr),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "NULL_FIELD"


def test_duplicate_rename_is_409(client: TestClient, team, auth, make_leave_type) -> None:
    make_leave_type("annual", 20)
    sick = make_leave_type("sick", 10)

    response = client.patch(
        f"/leave-types/{sick.id}", json={"name": "annual"}, headers=auth(team.hr)
    )

    assert response.status_code == 409
    assert response.json()["code"] == "NAME_IN_USE"


def test_changing_allowance_leaves_existing_balances_alone(
    client: TestClient, team, auth, make_leave_type, make_balance, db
) -> None:
    leave_type = make_leave_type("annual", 20)
    balance = make_balance(team.alice, leave_type, 2026, allowance=20)

    response = client.patch(
        f"/leave-types/{leave_type.id}",
        json={"yearly_allowance": 25},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    db.refresh(balance)
    assert balance.allowance == 20


def test_non_hr_cannot_update(client: TestClient, team, auth, make_leave_type) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.patch(
        f"/leave-types/{leave_type.id}",
        json={"name": "holiday"},
        headers=auth(team.alice),
    )

    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_delete_an_unreferenced_type(
    client: TestClient, team, auth, make_leave_type
) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.delete(f"/leave-types/{leave_type.id}", headers=auth(team.hr))

    assert response.status_code == 204
    assert (
        client.get(f"/leave-types/{leave_type.id}", headers=auth(team.hr)).status_code
        == 404
    )


def test_cannot_delete_a_type_used_by_a_request(
    client: TestClient, team, auth, make_leave_type, make_request
) -> None:
    leave_type = make_leave_type("annual", 20)
    make_request(team.alice, leave_type, date(2026, 3, 2), date(2026, 3, 2))

    response = client.delete(f"/leave-types/{leave_type.id}", headers=auth(team.hr))

    assert response.status_code == 409
    assert response.json()["code"] == "LEAVE_TYPE_IN_USE"


def test_cannot_delete_a_type_used_only_by_a_balance(
    client: TestClient, team, auth, make_leave_type, make_balance
) -> None:
    leave_type = make_leave_type("annual", 20)
    make_balance(team.alice, leave_type, 2026)

    response = client.delete(f"/leave-types/{leave_type.id}", headers=auth(team.hr))

    assert response.status_code == 409
    assert response.json()["code"] == "LEAVE_TYPE_IN_USE"


def test_non_hr_cannot_delete(client: TestClient, team, auth, make_leave_type) -> None:
    leave_type = make_leave_type("annual", 20)

    response = client.delete(f"/leave-types/{leave_type.id}", headers=auth(team.alice))

    assert response.status_code == 403
