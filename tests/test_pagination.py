"""Stage 8: pagination and filtering.

Covers the shared envelope on every list endpoint, and the filters on the new
``GET /leave-requests``. The three Stage 4 lists changing shape from a bare
array to ``Page[T]`` is a deliberate breaking change; the assertions here pin
the new shape so it cannot drift back.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.models import LeaveRequest
from app.schemas import Page


def _future_weekday(days: int = 30) -> date:
    candidate = date.today() + timedelta(days=days)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


@pytest.fixture
def team(db: Session, make_employee, make_leave_type):
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)
    manager = make_employee(
        "Marco", email="marco@example.com", role=Role.MANAGER, manager=hr
    )
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    bob = make_employee("Bob", email="bob@example.com", manager=manager)
    annual = make_leave_type("annual", 40)
    sick = make_leave_type("sick", 20)
    return {
        "hr": hr,
        "manager": manager,
        "alice": alice,
        "bob": bob,
        "annual": annual,
        "sick": sick,
    }


def _file(client, auth, employee, leave_type, start: date, days: int = 1, **extra):
    end = start
    counted = 0
    while True:
        if end.weekday() < 5:
            counted += 1
            if counted == days:
                break
        end += timedelta(days=1)
    response = client.post(
        "/leave-requests",
        headers=auth(employee),
        json={
            "leave_type_id": leave_type.id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            **extra,
        },
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


# --------------------------------------------------------------------------- #
# The envelope
# --------------------------------------------------------------------------- #
def test_page_derives_pages_from_total_and_size() -> None:
    assert Page.of([], total=0, page=1, page_size=20).pages == 0
    assert Page.of([], total=20, page=1, page_size=20).pages == 1
    assert Page.of([], total=21, page=1, page_size=20).pages == 2


def test_default_page_size_and_page(client, auth, team) -> None:
    response = client.get("/employees", headers=auth(team["hr"]))

    body = response.json()
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["total"] == 4
    assert body["pages"] == 1


def test_total_counts_beyond_the_page(client, auth, team) -> None:
    response = client.get("/employees?page_size=2", headers=auth(team["hr"]))

    body = response.json()
    assert len(body["items"]) == 2
    assert body["total"] == 4
    assert body["pages"] == 2


def test_pages_are_disjoint(client, auth, team) -> None:
    first = client.get("/employees?page_size=2&page=1", headers=auth(team["hr"]))
    second = client.get("/employees?page_size=2&page=2", headers=auth(team["hr"]))

    first_ids = {e["id"] for e in first.json()["items"]}
    second_ids = {e["id"] for e in second.json()["items"]}
    assert first_ids.isdisjoint(second_ids)
    assert first_ids | second_ids == {
        team["hr"].id,
        team["manager"].id,
        team["alice"].id,
        team["bob"].id,
    }


def test_a_page_past_the_end_is_empty_not_404(client, auth, team) -> None:
    response = client.get("/employees?page=99", headers=auth(team["hr"]))

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total"] == 4
    assert body["page"] == 99


@pytest.mark.parametrize("query", ["page=0", "page=-1", "page_size=0", "page_size=101"])
def test_out_of_range_paging_is_422(client, auth, team, query) -> None:
    response = client.get(f"/employees?{query}", headers=auth(team["hr"]))

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_ordering_is_stable_across_pages(client, auth, team) -> None:
    """Without an explicit ORDER BY, SQLite may return rows in any order."""
    collected = []
    for page in (1, 2, 3, 4):
        response = client.get(f"/employees?page_size=1&page={page}", headers=auth(team["hr"]))
        collected.extend(e["id"] for e in response.json()["items"])

    assert collected == sorted(collected)


@pytest.mark.parametrize(
    "path", ["/employees", "/leave-types", "/holidays"]
)
def test_every_list_returns_the_envelope(client, auth, team, path) -> None:
    response = client.get(path, headers=auth(team["hr"]))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "total", "page", "page_size", "pages"}


def test_scope_applies_before_pagination(client, auth, team) -> None:
    """``total`` must describe what the caller may see, not the whole table."""
    response = client.get("/employees?page_size=1", headers=auth(team["alice"]))

    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == team["alice"].id


# --------------------------------------------------------------------------- #
# Leave-request listing and filters
# --------------------------------------------------------------------------- #
def test_leave_requests_can_be_listed(client, auth, team) -> None:
    _file(client, auth, team["alice"], team["annual"], _future_weekday())

    response = client.get("/leave-requests", headers=auth(team["alice"]))

    assert response.status_code == 200
    assert response.json()["total"] == 1


def test_list_requires_identity(client) -> None:
    assert client.get("/leave-requests").status_code == 401


def test_list_is_scoped_to_the_caller(client, auth, team) -> None:
    _file(client, auth, team["alice"], team["annual"], _future_weekday())
    _file(client, auth, team["bob"], team["annual"], _future_weekday(40))

    as_alice = client.get("/leave-requests", headers=auth(team["alice"]))
    as_manager = client.get("/leave-requests", headers=auth(team["manager"]))
    as_hr = client.get("/leave-requests", headers=auth(team["hr"]))

    assert as_alice.json()["total"] == 1
    assert as_manager.json()["total"] == 2
    assert as_hr.json()["total"] == 2


def test_employee_id_outside_scope_yields_an_empty_page(client, auth, team) -> None:
    """The filter narrows scope; it must never widen it."""
    _file(client, auth, team["bob"], team["annual"], _future_weekday())

    response = client.get(
        f"/leave-requests?employee_id={team['bob'].id}", headers=auth(team["alice"])
    )

    assert response.status_code == 200
    assert response.json()["total"] == 0


def test_filter_by_status(client, auth, team, db) -> None:
    pending_id = _file(client, auth, team["alice"], team["annual"], _future_weekday())
    approved_id = _file(client, auth, team["alice"], team["annual"], _future_weekday(40))
    db.get(LeaveRequest, approved_id).status = LeaveStatus.APPROVED.value
    db.commit()

    response = client.get("/leave-requests?status=PENDING", headers=auth(team["alice"]))
    assert [r["id"] for r in response.json()["items"]] == [pending_id]


def test_status_filter_is_repeatable(client, auth, team, db) -> None:
    pending_id = _file(client, auth, team["alice"], team["annual"], _future_weekday())
    approved_id = _file(client, auth, team["alice"], team["annual"], _future_weekday(40))
    rejected_id = _file(client, auth, team["alice"], team["annual"], _future_weekday(60))
    db.get(LeaveRequest, approved_id).status = LeaveStatus.APPROVED.value
    db.get(LeaveRequest, rejected_id).status = LeaveStatus.REJECTED.value
    db.commit()

    response = client.get(
        "/leave-requests?status=PENDING&status=APPROVED", headers=auth(team["alice"])
    )

    assert sorted(r["id"] for r in response.json()["items"]) == sorted(
        [pending_id, approved_id]
    )


def test_filter_by_leave_type(client, auth, team) -> None:
    annual_id = _file(client, auth, team["alice"], team["annual"], _future_weekday())
    _file(client, auth, team["alice"], team["sick"], _future_weekday(40))

    response = client.get(
        f"/leave-requests?leave_type_id={team['annual'].id}", headers=auth(team["alice"])
    )

    assert [r["id"] for r in response.json()["items"]] == [annual_id]


def test_unknown_status_value_is_422(client, auth, team) -> None:
    response = client.get("/leave-requests?status=BOGUS", headers=auth(team["alice"]))

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_malformed_date_is_422(client, auth, team) -> None:
    response = client.get("/leave-requests?from_date=nope", headers=auth(team["alice"]))

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_reversed_date_window_is_422(client, auth, team) -> None:
    response = client.get(
        "/leave-requests?from_date=2027-02-01&to_date=2027-01-01",
        headers=auth(team["alice"]),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_DATE_RANGE"


# --------------------------------------------------------------------------- #
# Date window semantics
# --------------------------------------------------------------------------- #
def test_date_window_selects_overlapping_requests(client, auth, team) -> None:
    """A request straddling the window must be included, not excluded.

    Containment would hide a request that starts before the window but is still
    in progress during it -- the opposite of what a calendar query wants.
    """
    start = date(2027, 3, 1)
    while start.weekday() >= 5:
        start += timedelta(days=1)
    _file(client, auth, team["alice"], team["annual"], start, days=10)  # Mar 1 to ~Mar 12

    inside = client.get(
        "/leave-requests?from_date=2027-03-05&to_date=2027-03-06",
        headers=auth(team["alice"]),
    )
    before = client.get(
        "/leave-requests?from_date=2027-02-01&to_date=2027-02-28",
        headers=auth(team["alice"]),
    )

    assert inside.json()["total"] == 1
    assert before.json()["total"] == 0


def test_window_bounds_are_inclusive(client, auth, team) -> None:
    start = date(2027, 4, 5)  # a Monday
    _file(client, auth, team["alice"], team["annual"], start, days=1)

    exact = client.get(
        f"/leave-requests?from_date={start.isoformat()}&to_date={start.isoformat()}",
        headers=auth(team["alice"]),
    )

    assert exact.json()["total"] == 1


def test_filters_combine(client, auth, team) -> None:
    start = date(2027, 5, 3)
    while start.weekday() >= 5:
        start += timedelta(days=1)
    _file(client, auth, team["alice"], team["annual"], start)
    _file(client, auth, team["alice"], team["sick"], start + timedelta(days=7))

    response = client.get(
        f"/leave-requests?status=PENDING&leave_type_id={team['annual'].id}"
        f"&from_date={start.isoformat()}&to_date={(start + timedelta(days=30)).isoformat()}",
        headers=auth(team["alice"]),
    )

    assert response.json()["total"] == 1


def test_leave_request_pagination(client, auth, team) -> None:
    for offset in range(5):
        _file(client, auth, team["alice"], team["annual"], _future_weekday(30 + offset * 14))

    response = client.get("/leave-requests?page_size=2&page=2", headers=auth(team["alice"]))

    body = response.json()
    assert body["total"] == 5
    assert body["pages"] == 3
    assert len(body["items"]) == 2
    assert body["page"] == 2
