"""Stage 3: identity resolution, role guards, relationship and scope helpers.

Dependencies need a route to run through, and Stage 3 adds no endpoints. Each
test therefore attaches a throwaway route to the ``app`` fixture, the same way
``test_docs.py`` does. No application router is created at this stage.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.deps import (
    EMPLOYEE_ID_HEADER,
    get_current_employee,
    get_db,
    is_direct_manager,
    is_self,
    require_hr,
    require_roles,
    visible_employee_ids,
)
from app.enums import Role
from app.errors import UnauthorizedError
from app.models import Employee


@pytest.fixture
def routes(app):
    """Attach the identity endpoints these tests exercise."""

    @app.get("/_whoami")
    def _whoami(employee: Employee = Depends(get_current_employee)) -> dict:
        return {
            "id": employee.id,
            "role": employee.role,
            "manager_id": employee.manager_id,
        }

    @app.get("/_hr_only")
    def _hr_only(employee: Employee = Depends(require_hr)) -> dict:
        return {"id": employee.id}

    @app.get("/_manager_only")
    def _manager_only(
        employee: Employee = Depends(require_roles(Role.MANAGER)),
    ) -> dict:
        return {"id": employee.id}

    return app


@pytest.fixture
def client(routes, app) -> Iterator[TestClient]:
    """Override the shared client so the test routes exist before startup.

    Making the dependency explicit means a test cannot accidentally request
    ``client`` before ``routes`` and end up with an app that started without
    them.
    """
    with TestClient(app) as test_client:
        yield test_client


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
# Identity: 401 cases
# --------------------------------------------------------------------------- #
def test_missing_identity_header_is_401(client: TestClient) -> None:
    response = client.get("/_whoami")

    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_IDENTITY"


def test_blank_identity_header_is_401(client: TestClient) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: "   "})

    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_IDENTITY"


def test_non_integer_identity_is_401(client: TestClient) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: "abc"})

    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "MISSING_IDENTITY"
    assert EMPLOYEE_ID_HEADER in body["detail"]


def test_unknown_identity_is_401(client: TestClient) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: "999999"})

    assert response.status_code == 401
    assert response.json()["code"] == "UNKNOWN_EMPLOYEE"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("9" * 30, id="30-digits"),
        pytest.param(str(2**63), id="just-past-int64"),
        pytest.param("9" * 5000, id="5000-digits"),
        pytest.param("0" * 5000 + "7", id="padded-5000-digits"),
    ],
)
def test_oversized_identity_is_401_not_500(client: TestClient, value: str) -> None:
    """Every oversized form must be a 401.

    Two separate traps: a 30-digit id overflows SQLite's INTEGER when bound, and
    a 5000-digit id makes ``int()`` itself raise ``ValueError``. Neither may
    reach the client as a 500.
    """
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: value})

    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "UNKNOWN_EMPLOYEE"
    # The oversized value is not echoed back into the response body.
    assert value not in body["detail"]


def test_identity_with_leading_zeros_resolves_normally(
    client: TestClient, team
) -> None:
    """Significant digits decide the id, so padded zeros do not change it."""
    response = client.get(
        "/_whoami", headers={EMPLOYEE_ID_HEADER: "0" * 40 + str(team.alice.id)}
    )

    assert response.status_code == 200
    assert response.json()["id"] == team.alice.id


@pytest.mark.parametrize("value", ["0", "424242"])
def test_unmatched_numeric_identity_is_401(
    client: TestClient, value: str
) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: value})

    assert response.status_code == 401
    assert response.json()["code"] == "UNKNOWN_EMPLOYEE"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("1_0", id="underscore-separator"),
        pytest.param("-1", id="negative"),
        pytest.param("1e3", id="scientific-notation"),
        pytest.param("1.5", id="float"),
    ],
)
def test_non_canonical_numeric_identity_is_rejected(
    client: TestClient, value: str
) -> None:
    """Only plain ASCII digits identify an employee.

    ``int()`` alone would accept ``"1_0"`` as 10, letting a header reach an
    employee it does not literally name.
    """
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: value})

    assert response.status_code == 401
    assert response.json()["code"] == "MISSING_IDENTITY"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("١٢", id="arabic-indic-digits"),
        pytest.param("１２", id="fullwidth-digits"),
    ],
)
def test_non_ascii_digits_do_not_identify_an_employee(db, value: str) -> None:
    """``int()`` parses these, so they are checked without going over HTTP.

    HTTP headers cannot carry arbitrary non-ASCII values (the test client
    refuses to encode them), so the guard is exercised directly.
    """
    with pytest.raises(UnauthorizedError) as caught:
        get_current_employee(x_employee_id=value, db=db)

    assert caught.value.status_code == 401
    assert caught.value.code == "MISSING_IDENTITY"


def test_known_identity_returns_that_employee(
    client: TestClient, team
) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: str(team.alice.id)})

    assert response.status_code == 200
    assert response.json() == {
        "id": team.alice.id,
        "role": "employee",
        "manager_id": team.manager.id,
    }


def test_identity_header_may_have_surrounding_whitespace(
    client: TestClient, team
) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: f"  {team.bob.id} "})

    assert response.status_code == 200
    assert response.json()["id"] == team.bob.id


# --------------------------------------------------------------------------- #
# The role comes from the database, never from the request
# --------------------------------------------------------------------------- #
def test_client_supplied_role_header_is_ignored(
    client: TestClient, team
) -> None:
    response = client.get(
        "/_hr_only",
        headers={EMPLOYEE_ID_HEADER: str(team.alice.id), "X-Role": "hr"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_role_is_read_from_the_employee_record(
    client: TestClient, team
) -> None:
    response = client.get("/_whoami", headers={EMPLOYEE_ID_HEADER: str(team.hr.id)})

    assert response.json()["role"] == "hr"


# --------------------------------------------------------------------------- #
# Role guards: 403 cases
# --------------------------------------------------------------------------- #
def test_hr_role_guard_admits_hr(client: TestClient, team) -> None:
    response = client.get("/_hr_only", headers={EMPLOYEE_ID_HEADER: str(team.hr.id)})

    assert response.status_code == 200
    assert response.json()["id"] == team.hr.id


@pytest.mark.parametrize("member", ["manager", "alice", "nora"])
def test_hr_role_guard_refuses_everybody_else(
    client: TestClient, team, member: str
) -> None:
    employee = getattr(team, member)
    response = client.get("/_hr_only", headers={EMPLOYEE_ID_HEADER: str(employee.id)})

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_manager_role_guard_admits_manager(client: TestClient, team) -> None:
    response = client.get(
        "/_manager_only", headers={EMPLOYEE_ID_HEADER: str(team.manager.id)}
    )

    assert response.status_code == 200


def test_manager_role_guard_refuses_employee(
    client: TestClient, team
) -> None:
    response = client.get(
        "/_manager_only", headers={EMPLOYEE_ID_HEADER: str(team.alice.id)}
    )

    assert response.status_code == 403


def test_identity_is_checked_before_authorization(client: TestClient) -> None:
    """An unknown caller gets 401, not the 403 an anonymous probe would earn."""
    response = client.get("/_hr_only", headers={EMPLOYEE_ID_HEADER: "999999"})

    assert response.status_code == 401
    assert response.json()["code"] == "UNKNOWN_EMPLOYEE"


# --------------------------------------------------------------------------- #
# Relationship predicates
# --------------------------------------------------------------------------- #
def test_is_self(team) -> None:
    assert is_self(team.alice, team.alice) is True
    assert is_self(team.manager, team.alice) is False


def test_is_direct_manager_accepts_the_direct_manager(team) -> None:
    assert is_direct_manager(team.manager, team.alice) is True
    assert is_direct_manager(team.manager, team.bob) is True


def test_is_direct_manager_rejects_self(team) -> None:
    """A manager cannot approve their own leave."""
    assert is_direct_manager(team.manager, team.manager) is False


def test_is_direct_manager_rejects_unrelated_employee(team) -> None:
    assert is_direct_manager(team.alice, team.bob) is False


def test_is_direct_manager_rejects_hr_when_not_the_manager(team) -> None:
    """HR is not a fallback approver."""
    assert is_direct_manager(team.hr, team.alice) is False


def test_is_direct_manager_rejects_a_skip_level_manager(make_employee) -> None:
    grandboss = make_employee("Grace", email="grace@example.com", role=Role.MANAGER)
    boss = make_employee(
        "Marco", email="marco@example.com", role=Role.MANAGER, manager=grandboss
    )
    alice = make_employee("Alice", email="alice@example.com", manager=boss)

    assert is_direct_manager(grandboss, alice) is False
    assert is_direct_manager(boss, alice) is True


def test_is_direct_manager_rejects_an_employee_without_a_manager(team) -> None:
    assert is_direct_manager(team.manager, team.nora) is False


# --------------------------------------------------------------------------- #
# List scope
# --------------------------------------------------------------------------- #
def test_hr_sees_everybody(db, team) -> None:
    assert visible_employee_ids(db, team.hr) == sorted(
        [team.hr.id, team.manager.id, team.alice.id, team.bob.id, team.nora.id]
    )


def test_manager_sees_self_and_direct_reports_only(db, team) -> None:
    assert visible_employee_ids(db, team.manager) == sorted(
        [team.manager.id, team.alice.id, team.bob.id]
    )


def test_employee_sees_only_themselves(db, team) -> None:
    assert visible_employee_ids(db, team.alice) == [team.alice.id]


def test_scope_refuses_an_unpersisted_actor(db, team) -> None:
    """Fail closed rather than widening scope.

    A ``None`` id compiles to ``manager_id IS NULL``, matching every employee
    without a manager, and the resulting set cannot even be sorted.
    """
    unsaved = Employee(name="Ghost", email="ghost@example.com", role="employee")

    with pytest.raises(ValueError):
        visible_employee_ids(db, unsaved)


def test_manager_scope_excludes_skip_level_reports(db, make_employee) -> None:
    grandboss = make_employee("Grace", email="grace@example.com", role=Role.MANAGER)
    boss = make_employee(
        "Marco", email="marco@example.com", role=Role.MANAGER, manager=grandboss
    )
    alice = make_employee("Alice", email="alice@example.com", manager=boss)

    assert visible_employee_ids(db, grandboss) == sorted([grandboss.id, boss.id])
    assert alice.id not in visible_employee_ids(db, grandboss)


# --------------------------------------------------------------------------- #
# Session lifecycle
# --------------------------------------------------------------------------- #
class _RecordingSession:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _request_returning(session: _RecordingSession) -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(session_factory=lambda: session)
        )
    )


def test_get_db_closes_the_session_after_use() -> None:
    session = _RecordingSession()
    dependency = get_db(_request_returning(session))  # type: ignore[arg-type]

    yielded = next(dependency)
    assert yielded is session

    with pytest.raises(StopIteration):
        next(dependency)
    assert session.closed is True


def test_get_db_closes_the_session_when_the_route_raises() -> None:
    session = _RecordingSession()
    dependency = get_db(_request_returning(session))  # type: ignore[arg-type]

    next(dependency)
    with pytest.raises(RuntimeError):
        dependency.throw(RuntimeError("route failed"))

    assert session.closed is True
