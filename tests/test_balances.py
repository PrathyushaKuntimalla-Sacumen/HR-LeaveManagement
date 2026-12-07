"""Stage 4: balance reads, the leave-type fallback, and scope enforcement."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.enums import Role


@pytest.fixture
def team(make_employee):
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)
    manager = make_employee("Marco", email="manager@example.com", role=Role.MANAGER)
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    nora = make_employee("Nora", email="nora@example.com")
    return SimpleNamespace(hr=hr, manager=manager, alice=alice, nora=nora)


# --------------------------------------------------------------------------- #
# The leave-type fallback
# --------------------------------------------------------------------------- #
def test_no_stored_rows_falls_back_to_the_type_allowance(
    client: TestClient, team, auth, make_leave_type
) -> None:
    annual = make_leave_type("annual", 20)
    sick = make_leave_type("sick", 10)

    response = client.get(
        f"/employees/{team.alice.id}/balances", headers=auth(team.alice)
    )

    assert response.status_code == 200
    assert response.json() == [
        {"leave_type_id": annual.id, "year": date.today().year, "allowance": 20,
         "used_days": 0, "remaining": 20},
        {"leave_type_id": sick.id, "year": date.today().year, "allowance": 10,
         "used_days": 0, "remaining": 10},
    ]


def test_a_stored_row_overrides_the_fallback(
    client: TestClient, team, auth, make_leave_type, make_balance
) -> None:
    annual = make_leave_type("annual", 20)
    make_balance(team.alice, annual, 2026, allowance=15, used_days=4)

    response = client.get(
        f"/employees/{team.alice.id}/balances?year=2026", headers=auth(team.alice)
    )

    assert response.json() == [
        {"leave_type_id": annual.id, "year": 2026, "allowance": 15,
         "used_days": 4, "remaining": 11},
    ]


def test_stored_and_missing_types_are_mixed(
    client: TestClient, team, auth, make_leave_type, make_balance
) -> None:
    annual = make_leave_type("annual", 20)
    sick = make_leave_type("sick", 10)
    make_balance(team.alice, annual, 2026, allowance=20, used_days=5)

    response = client.get(
        f"/employees/{team.alice.id}/balances?year=2026", headers=auth(team.alice)
    )

    assert response.json() == [
        {"leave_type_id": annual.id, "year": 2026, "allowance": 20,
         "used_days": 5, "remaining": 15},
        {"leave_type_id": sick.id, "year": 2026, "allowance": 10,
         "used_days": 0, "remaining": 10},
    ]


def test_no_leave_types_yields_an_empty_list(
    client: TestClient, team, auth
) -> None:
    response = client.get(f"/employees/{team.alice.id}/balances", headers=auth(team.alice))

    assert response.status_code == 200
    assert response.json() == []


# --------------------------------------------------------------------------- #
# Scope
# --------------------------------------------------------------------------- #
def test_self_reads_their_balances_even_without_a_manager(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)

    response = client.get(f"/employees/{team.nora.id}/balances", headers=auth(team.nora))

    assert response.status_code == 200


def test_manager_reads_a_direct_reports_balances(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)

    response = client.get(
        f"/employees/{team.alice.id}/balances", headers=auth(team.manager)
    )

    assert response.status_code == 200


def test_hr_reads_anybodys_balances(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)

    response = client.get(
        f"/employees/{team.nora.id}/balances", headers=auth(team.hr)
    )

    assert response.status_code == 200


def test_unrelated_employee_is_404(client: TestClient, team, auth) -> None:
    response = client.get(f"/employees/{team.nora.id}/balances", headers=auth(team.alice))

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_skip_level_report_is_404(client: TestClient, make_employee, auth) -> None:
    grandboss = make_employee("Grace", email="grace@example.com", role=Role.MANAGER)
    boss = make_employee(
        "Marco", email="marco@example.com", role=Role.MANAGER, manager=grandboss
    )
    alice = make_employee("Alice", email="alice@example.com", manager=boss)

    response = client.get(f"/employees/{alice.id}/balances", headers=auth(grandboss))

    assert response.status_code == 404


def test_unknown_employee_is_404(client: TestClient, team, auth) -> None:
    response = client.get("/employees/999999/balances", headers=auth(team.hr))

    assert response.status_code == 404


def test_requires_identity(client: TestClient) -> None:
    assert client.get("/employees/1/balances").status_code == 401


# --------------------------------------------------------------------------- #
# The year parameter
# --------------------------------------------------------------------------- #
def test_year_defaults_to_the_current_year(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)

    response = client.get(f"/employees/{team.alice.id}/balances", headers=auth(team.alice))

    assert response.json()[0]["year"] == date.today().year


def test_an_explicit_year_is_honoured(
    client: TestClient, team, auth, make_leave_type
) -> None:
    make_leave_type("annual", 20)

    response = client.get(
        f"/employees/{team.alice.id}/balances?year=2027", headers=auth(team.alice)
    )

    assert response.json()[0]["year"] == 2027


def test_year_zero_is_rejected(client: TestClient, team, auth) -> None:
    response = client.get(
        f"/employees/{team.alice.id}/balances?year=0", headers=auth(team.alice)
    )

    assert response.status_code == 422


def test_a_balance_from_another_year_is_not_used(
    client: TestClient, team, auth, make_leave_type, make_balance
) -> None:
    annual = make_leave_type("annual", 20)
    make_balance(team.alice, annual, 2025, allowance=20, used_days=9)

    response = client.get(
        f"/employees/{team.alice.id}/balances?year=2026", headers=auth(team.alice)
    )

    assert response.json()[0]["used_days"] == 0
