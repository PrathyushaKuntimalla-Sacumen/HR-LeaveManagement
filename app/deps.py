"""Identity and authorization dependencies.

The client sends only ``X-Employee-Id``. The role is read from that employee's
record, never from a header, so a caller cannot claim ``hr`` simply by saying
so. This is identity, not authentication: real auth is a documented next step.

**Order of checks**, which later stages should preserve:

    identity (401)  ->  authorization (403)  ->  state (404/409)

Three kinds of guard live here:

* ``get_current_employee``, ``require_roles`` and ``require_hr`` — role guards.
* ``is_self`` and ``is_direct_manager`` — relationship predicates used by the
  approval and cancellation rules. Approval authority follows the
  ``manager_id`` link, **not** the role: a manager decides only for their own
  direct reports, and HR is not a fallback approver.
* ``visible_employee_ids`` — the employee scope a list endpoint may show.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import Role
from app.errors import ForbiddenError, UnauthorizedError
from app.models import Employee

#: Request header carrying the caller's employee id.
EMPLOYEE_ID_HEADER = "X-Employee-Id"

#: Bounds of SQLite's signed 64-bit INTEGER column type. An id outside this
#: range cannot match any row, and must not reach the driver: passing it to
#: ``Session.get`` raises ``OverflowError`` and would surface as a 500.
_SQLITE_INT_MIN = -(2**63)
_SQLITE_INT_MAX = 2**63 - 1

#: Digits in ``_SQLITE_INT_MAX``. Any longer input is out of range, so it is
#: rejected without being converted -- ``int()`` itself refuses strings beyond
#: a few thousand digits, which would otherwise become a 500.
_MAX_ID_DIGITS = len(str(_SQLITE_INT_MAX))


def get_db(request: Request) -> Iterator[Session]:
    """Yield a session for one request and always close it.

    Reads only: committing is the caller's job. Mutating endpoints wrap their
    work in ``app.database.write_transaction`` so the whole change is atomic.
    """
    db: Session = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def get_current_employee(
    # Declared optional so a missing header reaches our handler and gets the
    # documented 401 body; ``required=True`` would let FastAPI answer 422 first.
    x_employee_id: str | None = Header(
        default=None,
        alias=EMPLOYEE_ID_HEADER,
        description=(
            "Caller's employee id, as plain digits. Required in practice: "
            "omitting it returns 401 MISSING_IDENTITY."
        ),
    ),
    db: Session = Depends(get_db),
) -> Employee:
    """Resolve the caller from ``X-Employee-Id``.

    The header must be a non-empty run of ASCII digits, optionally padded with
    whitespace. Anything else -- missing, blank, ``"abc"``, ``"-1"``, ``"+1"``,
    ``"1.5"``, ``"1_0"`` -- means the caller has not identified themselves, so
    the response is 401 ``MISSING_IDENTITY``. A well-formed id that matches no
    row is 401 ``UNKNOWN_EMPLOYEE``: the account may have been removed, and
    either way the request cannot be attributed.
    """
    raw = (x_employee_id or "").strip()
    if not raw:
        raise UnauthorizedError(
            f"Missing {EMPLOYEE_ID_HEADER} header.",
            code="MISSING_IDENTITY",
        )

    # Require plain ASCII digits. ``int()`` would also accept "1_0" (underscore
    # separators) and non-ASCII digits such as Arabic-Indic numerals, either of
    # which could silently resolve to a real employee.
    if not raw.isascii() or not raw.isdigit():
        raise UnauthorizedError(
            f"{EMPLOYEE_ID_HEADER} must be an integer employee id.",
            code="MISSING_IDENTITY",
        )

    # Leading zeros are insignificant, so normalise before bounding the length.
    # Converting an unbounded digit run is not free, and ``int()`` itself raises
    # past a few thousand digits -- a ValueError that would escape as a 500.
    significant = raw.lstrip("0")
    if len(significant) > _MAX_ID_DIGITS:
        raise UnauthorizedError(
            "No employee exists with that id.", code="UNKNOWN_EMPLOYEE"
        )
    employee_id = int(significant or "0")

    # An id outside the column's range cannot identify a row. Reject it here
    # rather than letting the driver raise while binding the parameter. The
    # value is not echoed back: it may be arbitrarily long.
    if not _SQLITE_INT_MIN <= employee_id <= _SQLITE_INT_MAX:
        raise UnauthorizedError(
            "No employee exists with that id.", code="UNKNOWN_EMPLOYEE"
        )

    employee = db.get(Employee, employee_id)
    if employee is None:
        raise UnauthorizedError(
            f"No employee exists with id {employee_id}.",
            code="UNKNOWN_EMPLOYEE",
        )
    return employee


def require_roles(*allowed: Role) -> Callable[..., Employee]:
    """Build a dependency that admits only the listed roles.

    The role is compared against the database value, so presenting a role
    header has no effect.
    """
    allowed_values = frozenset(role.value for role in allowed)

    def _guard(employee: Employee = Depends(get_current_employee)) -> Employee:
        if employee.role not in allowed_values:
            wanted = ", ".join(sorted(allowed_values))
            raise ForbiddenError(
                f"This action requires one of these roles: {wanted}.",
                code="FORBIDDEN",
            )
        return employee

    return _guard


#: Dependency for endpoints reserved to HR (employees, leave types, holidays).
require_hr = require_roles(Role.HR)


def is_self(actor: Employee, other: Employee) -> bool:
    """True when ``actor`` is the same employee as ``other``."""
    return actor.id is not None and actor.id == other.id


def is_direct_manager(actor: Employee, employee: Employee) -> bool:
    """True when ``actor`` is ``employee``'s direct manager.

    Deliberately narrow: returns False for the employee themselves, for a
    manager further up the chain, and for anybody unrelated. Approval rights
    come from this relationship, not from the ``manager`` role.
    """
    if actor.id is None or employee.id is None:
        return False
    if actor.id == employee.id:
        return False
    return employee.manager_id == actor.id


def visible_employee_ids(db: Session, actor: Employee) -> list[int]:
    """The employees whose records ``actor`` may list, as sorted ids.

    HR sees everybody. Everyone else sees themselves plus their direct reports,
    which yields exactly ``[self]`` for someone without reports. Scoping is
    driven by the ``manager_id`` link rather than the role, so a manager never
    sees a skip-level report's leave.

    ``actor`` must be a persisted employee (as returned by
    ``get_current_employee``); an unflushed one has no id to scope by.
    """
    if actor.id is None:
        # Fail closed. Binding None below compiles to ``manager_id IS NULL``,
        # which matches every employee without a manager; the resulting set then
        # cannot even be sorted. An id-less actor is a programming error.
        raise ValueError("visible_employee_ids requires a persisted employee")

    if actor.role == Role.HR.value:
        return list(db.scalars(select(Employee.id).order_by(Employee.id)))

    report_ids = db.scalars(
        select(Employee.id)
        .where(Employee.manager_id == actor.id)
        .order_by(Employee.id)
    )
    return sorted({actor.id, *report_ids})
