"""Stage 4: holiday CRUD, duplicate dates, and the new HolidayUpdate schema."""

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
def test_hr_creates_a_holiday(client: TestClient, team, auth) -> None:
    response = client.post(
        "/holidays",
        json={"date": "2026-12-25", "name": "Christmas Day"},
        headers=auth(team.hr),
    )

    assert response.status_code == 201
    assert response.json()["date"] == "2026-12-25"


def test_non_hr_cannot_create_a_holiday(client: TestClient, team, auth) -> None:
    response = client.post(
        "/holidays",
        json={"date": "2026-12-25", "name": "Christmas Day"},
        headers=auth(team.alice),
    )

    assert response.status_code == 403


def test_duplicate_date_is_409(
    client: TestClient, team, auth, make_holiday
) -> None:
    make_holiday(date(2026, 12, 25), "Christmas Day")

    response = client.post(
        "/holidays",
        json={"date": "2026-12-25", "name": "Again"},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "HOLIDAY_EXISTS"


def test_malformed_date_is_rejected(client: TestClient, team, auth) -> None:
    response = client.post(
        "/holidays",
        json={"date": "25-12-2026", "name": "Christmas"},
        headers=auth(team.hr),
    )

    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
def test_list_is_ordered_by_date(
    client: TestClient, team, auth, make_holiday
) -> None:
    make_holiday(date(2026, 12, 25), "Christmas")
    make_holiday(date(2026, 1, 1), "New Year")

    response = client.get("/holidays", headers=auth(team.alice))

    assert [h["date"] for h in response.json()["items"]] == [
        "2026-01-01",
        "2026-12-25",
    ]


def test_list_requires_identity(client: TestClient) -> None:
    assert client.get("/holidays").status_code == 401


def test_read_one_holiday(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.get(f"/holidays/{holiday.id}", headers=auth(team.alice))

    assert response.status_code == 200
    assert response.json()["name"] == "Christmas"


def test_unknown_holiday_is_404(client: TestClient, team, auth) -> None:
    assert client.get("/holidays/999999", headers=auth(team.hr)).status_code == 404


# --------------------------------------------------------------------------- #
# Update
# --------------------------------------------------------------------------- #
def test_hr_updates_date_and_name(
    client: TestClient, team, auth, make_holiday
) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}",
        json={"date": "2026-12-26", "name": "Boxing Day"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": holiday.id,
        "date": "2026-12-26",
        "name": "Boxing Day",
    }


def test_name_only_update_proves_date_is_optional(
    client: TestClient, team, auth, make_holiday
) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}", json={"name": "Xmas"}, headers=auth(team.hr)
    )

    assert response.status_code == 200
    assert response.json()["date"] == "2026-12-25"
    assert response.json()["name"] == "Xmas"


def test_updating_to_its_own_date_is_not_a_conflict(
    client: TestClient, team, auth, make_holiday
) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}",
        json={"date": "2026-12-25", "name": "Christmas Day"},
        headers=auth(team.hr),
    )

    assert response.status_code == 200


def test_empty_update_is_400(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}", json={}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "EMPTY_UPDATE"


def test_null_name_is_400(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}", json={"name": None}, headers=auth(team.hr)
    )

    assert response.status_code == 400
    assert response.json()["code"] == "NULL_FIELD"


def test_colliding_date_is_409(client: TestClient, team, auth, make_holiday) -> None:
    make_holiday(date(2026, 1, 1), "New Year")
    christmas = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{christmas.id}",
        json={"date": "2026-01-01"},
        headers=auth(team.hr),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "HOLIDAY_EXISTS"


def test_non_hr_cannot_update(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.patch(
        f"/holidays/{holiday.id}", json={"name": "Nope"}, headers=auth(team.alice)
    )

    assert response.status_code == 403


# --------------------------------------------------------------------------- #
# Delete
# --------------------------------------------------------------------------- #
def test_hr_deletes_a_holiday(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.delete(f"/holidays/{holiday.id}", headers=auth(team.hr))

    assert response.status_code == 204
    assert (
        client.get(f"/holidays/{holiday.id}", headers=auth(team.hr)).status_code == 404
    )


def test_non_hr_cannot_delete(client: TestClient, team, auth, make_holiday) -> None:
    holiday = make_holiday(date(2026, 12, 25), "Christmas")

    response = client.delete(f"/holidays/{holiday.id}", headers=auth(team.alice))

    assert response.status_code == 403
