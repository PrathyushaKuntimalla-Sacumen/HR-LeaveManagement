"""Stage 6: the workflow rules, tested without HTTP.

These call the service directly, so the conditional-update gate and the balance
deduction are proven independently of the router. Two-thread concurrency is
Stage 7; here the same gate is exercised by calling ``transition`` twice.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.enums import LeaveStatus, Role
from app.errors import ConflictError, ForbiddenError
from app.models import LeaveBalance
from app.services import leave_requests as service


@pytest.fixture
def staff(db: Session, make_employee, make_leave_type):
    boss = make_employee("Boss", email="boss@example.com", role=Role.MANAGER)
    worker = make_employee("Worker", email="worker@example.com", manager=boss)
    peer = make_employee("Peer", email="peer@example.com")
    leave_type = make_leave_type("annual", 20)
    return {"boss": boss, "worker": worker, "peer": peer, "type": leave_type}


def _future(days: int = 30) -> date:
    candidate = date.today() + timedelta(days=days)
    while candidate.weekday() >= 5:
        candidate += timedelta(days=1)
    return candidate


# --------------------------------------------------------------------------- #
# Authorization
# --------------------------------------------------------------------------- #
def test_ensure_may_decide_admits_the_direct_manager(db, staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], _future(), _future(34)
    )
    service.ensure_may_decide(db, staff["boss"], request)  # does not raise


@pytest.mark.parametrize("actor_key", ["worker", "peer"])
def test_ensure_may_decide_refuses_self_and_peers(
    db, staff, make_request, actor_key
) -> None:
    request = make_request(
        staff["worker"], staff["type"], _future(), _future(34)
    )

    with pytest.raises(ForbiddenError):
        service.ensure_may_decide(db, staff[actor_key], request)


# --------------------------------------------------------------------------- #
# Transition gate
# --------------------------------------------------------------------------- #
def test_transition_moves_a_pending_request(db, staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], _future(), _future(34)
    )

    won = service.transition(
        db,
        request_id=request.id,
        new_status=LeaveStatus.APPROVED,
        decided_by=staff["boss"].id,
    )
    db.commit()

    assert won is True
    db.expire_all()
    assert db.get(type(request), request.id).status == LeaveStatus.APPROVED.value


def test_transition_returns_false_on_a_second_call(db, staff, make_request) -> None:
    """The conditional UPDATE is the gate: only the first call matches a row."""
    request = make_request(
        staff["worker"], staff["type"], _future(), _future(34)
    )
    first = service.transition(
        db,
        request_id=request.id,
        new_status=LeaveStatus.APPROVED,
        decided_by=staff["boss"].id,
    )
    second = service.transition(
        db,
        request_id=request.id,
        new_status=LeaveStatus.REJECTED,
        decided_by=staff["boss"].id,
    )
    db.commit()

    assert (first, second) == (True, False)


def test_transition_honours_not_before(db, staff, make_request) -> None:
    """Cancellation's date condition is part of the same statement."""
    request = make_request(
        staff["worker"], staff["type"], date.today(), date.today() + timedelta(days=2)
    )

    won = service.transition(
        db,
        request_id=request.id,
        new_status=LeaveStatus.CANCELLED,
        decided_by=staff["worker"].id,
        not_before=date.today(),
    )

    assert won is False


def test_ensure_decidable_rejects_a_decided_request(db, staff, make_request) -> None:
    request = make_request(
        staff["worker"],
        staff["type"],
        _future(),
        _future(34),
        status=LeaveStatus.APPROVED,
    )

    with pytest.raises(ConflictError) as caught:
        service.ensure_decidable(request)
    assert caught.value.code == "NOT_PENDING"


# --------------------------------------------------------------------------- #
# Cancellation rule
# --------------------------------------------------------------------------- #
def test_ensure_cancellable_admits_a_future_pending_request(staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], _future(), _future(34)
    )
    service.ensure_cancellable(request, date.today())  # does not raise


def test_ensure_cancellable_rejects_a_request_starting_today(staff, make_request) -> None:
    request = make_request(
        staff["worker"], staff["type"], date.today(), date.today() + timedelta(days=2)
    )

    with pytest.raises(ConflictError) as caught:
        service.ensure_cancellable(request, date.today())
    assert caught.value.code == "CANNOT_CANCEL_STARTED"


# --------------------------------------------------------------------------- #
# Deduction
# --------------------------------------------------------------------------- #
def test_deduct_creates_the_row_with_the_type_allowance(db, staff) -> None:
    service.deduct_balance(
        db,
        employee_id=staff["worker"].id,
        leave_type=staff["type"],
        breakdown={2026: 3},
    )
    db.commit()

    balance = db.query(LeaveBalance).one()
    assert (balance.allowance, balance.used_days) == (20, 3)


def test_deduct_refuses_to_create_a_row_beyond_the_allowance(db, staff) -> None:
    with pytest.raises(ConflictError) as caught:
        service.deduct_balance(
            db,
            employee_id=staff["worker"].id,
            leave_type=staff["type"],
            breakdown={2026: 21},
        )
    assert caught.value.code == "INSUFFICIENT_BALANCE"


def test_deduct_updates_an_existing_row(db, staff, make_balance) -> None:
    make_balance(staff["worker"], staff["type"], 2026, allowance=20, used_days=4)

    service.deduct_balance(
        db,
        employee_id=staff["worker"].id,
        leave_type=staff["type"],
        breakdown={2026: 3},
    )
    db.commit()

    db.expire_all()
    assert db.query(LeaveBalance).one().used_days == 7


def test_deduct_refuses_when_the_existing_row_is_short(db, staff, make_balance) -> None:
    make_balance(staff["worker"], staff["type"], 2026, allowance=5, used_days=4)

    with pytest.raises(ConflictError) as caught:
        service.deduct_balance(
            db,
            employee_id=staff["worker"].id,
            leave_type=staff["type"],
            breakdown={2026: 2},
        )
    assert caught.value.code == "INSUFFICIENT_BALANCE"


def test_deduct_handles_each_year_independently(db, staff) -> None:
    service.deduct_balance(
        db,
        employee_id=staff["worker"].id,
        leave_type=staff["type"],
        breakdown={2026: 1, 2027: 2},
    )
    db.commit()

    rows = {(b.year, b.used_days) for b in db.query(LeaveBalance).all()}
    assert rows == {(2026, 1), (2027, 2)}
