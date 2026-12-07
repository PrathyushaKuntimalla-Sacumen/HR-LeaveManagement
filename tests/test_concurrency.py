"""Stage 7: the concurrency guarantees, exercised with real threads.

These are the acceptance checks that cannot be proven single-threaded:

* two simultaneous approvals of one request produce one success and one 409,
  and the balance is deducted exactly once;
* two requests competing for the same balance cannot both be approved when
  together they exceed it;
* two overlapping creates racing each other cannot both succeed;
* lock contention past ``busy_timeout`` is a retryable 503, not a 500.

The threads share one ``TestClient``, which runs each request in its own
worker thread and its own session. That is the same arrangement the app uses
under uvicorn, so the races are real, not simulated.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.models import Employee, LeaveBalance, LeaveRequest


def _run_concurrently(calls: list[Callable[[], tuple[int, str]]]) -> list[tuple[int, str]]:
    """Start every call on its own thread and return their results.

    A barrier makes the threads start together, so the requests overlap in the
    window that matters rather than being serialised by thread-startup latency.
    """
    barrier = threading.Barrier(len(calls))
    results: list[tuple[int, str]] = [(-1, "") for _ in calls]
    errors: list[BaseException] = []

    def worker(index: int, call: Callable[[], tuple[int, str]]) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(i, call)) for i, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    if errors:
        raise errors[0]
    return results


def _future_weekday(days: int = 30) -> date:
    candidate = date.today() + timedelta(days=days)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


def _range_of(working_days: int, start: date | None = None) -> tuple[date, date]:
    """A range starting on a weekday that contains exactly ``working_days``.

    Weekends are skipped, so ``_range_of(5)`` spans Monday-to-Friday rather than
    Monday-to-(Friday+1). Without this the test asserts a count the server
    never computes, which is a test bug that looks like an application bug.
    """
    current = start or _future_weekday()
    first = current if current.weekday() < 5 else None
    counted = 0
    while True:
        if current.weekday() < 5:
            if first is None:
                first = current
            counted += 1
            if counted == working_days:
                return first, current
        current += timedelta(days=1)


@pytest.fixture
def team(db: Session, make_employee, make_leave_type):
    manager = make_employee("Marco", email="marco@example.com", role=Role.MANAGER)
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    leave_type = make_leave_type("annual", 20)
    return {"manager": manager, "alice": alice, "type": leave_type}


def _file(client, auth, employee, leave_type, start: date, end: date) -> int:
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


def _approve_call(client, auth, manager, request_id: int):
    def call() -> tuple[int, str]:
        response = client.post(
            f"/leave-requests/{request_id}/approve", headers=auth(manager)
        )
        body = response.json()
        return response.status_code, body.get("code") or body.get("status")

    return call


# --------------------------------------------------------------------------- #
# One request, two approvals
# --------------------------------------------------------------------------- #
def test_two_simultaneous_approvals_let_exactly_one_win(client, auth, team) -> None:
    request_id = _file(client, auth, team["alice"], team["type"], _future_weekday(), _future_weekday(34))

    results = _run_concurrently(
        [_approve_call(client, auth, team["manager"], request_id) for _ in range(2)]
    )

    statuses = sorted(status for status, _ in results)
    assert statuses == [200, 409]
    loser = next(code for status, code in results if status == 409)
    assert loser in {"NOT_PENDING", "ALREADY_DECIDED"}


def test_two_simultaneous_approvals_deduct_once(client, auth, team, db) -> None:
    start, end = _range_of(5)
    request_id = _file(client, auth, team["alice"], team["type"], start, end)

    _run_concurrently(
        [_approve_call(client, auth, team["manager"], request_id) for _ in range(2)]
    )

    assert db.query(LeaveBalance).one().used_days == 5


def test_the_request_ends_up_approved(client, auth, team, db) -> None:
    request_id = _file(client, auth, team["alice"], team["type"], _future_weekday(), _future_weekday(34))

    _run_concurrently(
        [_approve_call(client, auth, team["manager"], request_id) for _ in range(2)]
    )

    db.expire_all()
    assert db.get(LeaveRequest, request_id).status == LeaveStatus.APPROVED.value


def test_four_simultaneous_approvals_still_deduct_once(client, auth, team, db) -> None:
    """More contenders must not open a second deduction window."""
    start, end = _range_of(3)
    request_id = _file(client, auth, team["alice"], team["type"], start, end)

    results = _run_concurrently(
        [_approve_call(client, auth, team["manager"], request_id) for _ in range(4)]
    )

    assert sorted(status for status, _ in results) == [200, 409, 409, 409]
    assert db.query(LeaveBalance).one().used_days == 3


def test_approve_and_reject_racing_produce_one_outcome(client, auth, team) -> None:
    """The status condition must let only one transition through, whichever wins."""
    start, end = _range_of(4)
    request_id = _file(client, auth, team["alice"], team["type"], start, end)

    def decide(action: str):
        def call() -> tuple[int, str]:
            response = client.post(
                f"/leave-requests/{request_id}/{action}", headers=auth(team["manager"])
            )
            body = response.json()
            return response.status_code, body.get("code") or body.get("status")

        return call

    results = _run_concurrently([decide("approve"), decide("reject")])

    assert sorted(status for status, _ in results) == [200, 409]
    assert sorted(code for _, code in results if code in {"APPROVED", "REJECTED"}) in (
        ["APPROVED"],
        ["REJECTED"],
    )


# --------------------------------------------------------------------------- #
# Two requests competing for one balance
# --------------------------------------------------------------------------- #
def test_competing_approvals_cannot_overdraw_the_balance(
    client, auth, make_employee, make_leave_type, db
) -> None:
    """Each request fits alone; together they do not. Only one may approve.

    This is the case the per-request "already decided" gate does not cover: the
    protection is the conditional balance update, not the status flip.
    """
    manager = make_employee("Marco", email="marco@example.com", role=Role.MANAGER)
    alice = make_employee("Alice", email="alice@example.com", manager=manager)
    leave_type = make_leave_type("annual", 5)

    first_start, first_end = _range_of(3)
    second_start, second_end = _range_of(3, first_end + timedelta(days=14))
    first_id = _file(client, auth, alice, leave_type, first_start, first_end)
    second_id = _file(client, auth, alice, leave_type, second_start, second_end)

    _run_concurrently(
        [
            _approve_call(client, auth, manager, first_id),
            _approve_call(client, auth, manager, second_id),
        ]
    )

    balance = db.query(LeaveBalance).one()
    assert balance.used_days <= balance.allowance
    assert balance.used_days == 3
    approved = (
        db.query(LeaveRequest)
        .filter(LeaveRequest.status == LeaveStatus.APPROVED.value)
        .count()
    )
    assert approved == 1


# --------------------------------------------------------------------------- #
# Creates racing each other
# --------------------------------------------------------------------------- #
def test_overlapping_creates_cannot_both_succeed(client, auth, team, db) -> None:
    start, end = _range_of(3)
    payload = {
        "leave_type_id": team["type"].id,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }

    def create() -> tuple[int, str]:
        response = client.post(
            "/leave-requests", headers=auth(team["alice"]), json=payload
        )
        return response.status_code, response.json().get("code", "created")

    results = _run_concurrently([create, create])

    assert sorted(status for status, _ in results) == [201, 409]
    assert db.query(LeaveRequest).count() == 1


def test_duplicate_email_creates_cannot_both_succeed(
    client, auth, make_employee, db
) -> None:
    """The Stage 4 duplicate pre-check must hold under contention too."""
    hr = make_employee("Harriet", email="hr@example.com", role=Role.HR)

    def create() -> tuple[int, str]:
        response = client.post(
            "/employees",
            headers=auth(hr),
            json={"name": "Dup", "email": "dup@example.com"},
        )
        return response.status_code, response.json().get("code", "created")

    results = _run_concurrently([create, create, create])

    assert sorted(status for status, _ in results) == [201, 409, 409]
    assert db.query(Employee).filter(Employee.email == "dup@example.com").count() == 1


# --------------------------------------------------------------------------- #
# Lock contention
# --------------------------------------------------------------------------- #
@pytest.fixture
def lock_app(tmp_path):
    """A separate app whose busy timeout is 100 ms, so these tests stay quick.

    The default five seconds would be spent waiting on every contended request.
    The HR user is created in *this* database; reusing an id from the shared
    fixture would resolve to a different row and return 401.
    """
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'locked.db'}", sql_busy_timeout_ms=100
    )
    app = create_app(settings)
    with TestClient(app) as client:
        with app.state.session_factory() as seed:
            hr = Employee(name="Harriet", email="hr@example.com", role=Role.HR.value)
            seed.add(hr)
            seed.commit()
            hr_id = hr.id
        yield client, app, {"X-Employee-Id": str(hr_id)}


def test_lock_contention_is_a_retryable_503(lock_app) -> None:
    """A writer holding the lock past ``busy_timeout`` must not surface as a 500."""
    client, app, header = lock_app

    holder = app.state.session_factory()
    holder.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        response = client.post(
            "/employees",
            headers=header,
            json={"name": "Blocked", "email": "blocked@example.com"},
        )
    finally:
        holder.rollback()
        holder.close()

    assert response.status_code == 503
    assert response.json() == {
        "detail": "The database is busy. Please retry the request.",
        "code": "DATABASE_BUSY",
    }
    assert response.headers["Retry-After"] == "1"


def test_a_retry_after_contention_succeeds(lock_app) -> None:
    """The 503 is genuinely transient: once the lock clears, the request works."""
    client, app, header = lock_app
    payload = {"name": "X", "email": "x@example.com"}

    holder = app.state.session_factory()
    holder.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        blocked = client.post("/employees", headers=header, json=payload)
    finally:
        holder.rollback()
        holder.close()

    retried = client.post("/employees", headers=header, json=payload)

    assert blocked.status_code == 503
    assert retried.status_code == 201


def test_a_locked_read_still_succeeds(lock_app) -> None:
    """``BEGIN IMMEDIATE`` blocks writers, not readers: a read must not 503."""
    client, app, header = lock_app

    holder = app.state.session_factory()
    holder.connection().exec_driver_sql("BEGIN IMMEDIATE")
    try:
        response = client.get("/employees", headers=header)
    finally:
        holder.rollback()
        holder.close()

    assert response.status_code == 200


# --------------------------------------------------------------------------- #
# Error mapping
# --------------------------------------------------------------------------- #
def test_an_uncaught_integrity_error_becomes_a_409(app) -> None:
    """A missed service-level check must not reach the client as a 500.

    No endpoint should trigger this in normal operation; it is the backstop for
    a rule the service layer failed to pre-check.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import IntegrityError

    @app.get("/_test_integrity")
    def _raise() -> None:
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

    with TestClient(app) as client:
        response = client.get("/_test_integrity")

    assert response.status_code == 409
    assert response.json()["code"] == "CONSTRAINT_VIOLATION"


def test_an_unrelated_operational_error_is_not_masked(app) -> None:
    """Only lock contention maps to 503; a real fault must keep propagating.

    Masquerading a genuine database fault as "busy, retry" would hide bugs and
    invite pointless retries, so the handler re-raises anything else.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError

    @app.get("/_test_operational")
    def _raise() -> None:
        raise OperationalError("SELECT", {}, Exception("no such table: missing"))

    with TestClient(app) as client:
        with pytest.raises(OperationalError):
            client.get("/_test_operational")
