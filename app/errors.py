"""Domain errors and their HTTP representation.

Every error raised deliberately by the application carries a machine-readable
``code`` and a human-readable ``detail``, which is the error body promised by
the acceptance checks:

    {"detail": "...", "code": "LEAVE_OVERLAP"}

Framework-level schema validation keeps FastAPI's native list-of-errors
``detail`` so clients can locate the offending fields; it only gains a
``VALIDATION_ERROR`` code wrapper.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError

#: SQLite's message when another writer holds the lock past ``busy_timeout``.
_LOCKED_MARKERS = ("database is locked", "database table is locked")


class DomainError(Exception):
    """Base class for expected, client-facing failures."""

    status_code: int = 400
    code: str = "DOMAIN_ERROR"

    def __init__(
        self,
        detail: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class BadRequestError(DomainError):
    status_code = 400


class UnauthorizedError(DomainError):
    """Missing or unknown identity."""

    status_code = 401
    code = "MISSING_IDENTITY"


class ForbiddenError(DomainError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(DomainError):
    status_code = 404
    code = "NOT_FOUND"


class UnprocessableError(DomainError):
    """Well-formed input that the calendar or current state cannot satisfy.

    Used where the body is syntactically valid but semantically impossible --
    a date range with no working days, or dates that become reversed after a
    PATCH is merged with the stored row.
    """

    status_code = 422
    code = "UNPROCESSABLE"


class ConflictError(DomainError):
    """A request that is valid syntactically but conflicts with current state."""

    status_code = 409


class ServiceUnavailableError(DomainError):
    """A transient condition that the caller can retry (lock contention)."""

    status_code = 503
    code = "DATABASE_BUSY"


def error_body(detail: Any, code: str) -> dict[str, Any]:
    return {"detail": detail, "code": code}


def install_error_handlers(app: FastAPI) -> None:
    """Register handlers on ``app``; kept in one place so responses stay uniform."""

    @app.exception_handler(DomainError)
    async def _handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.detail, exc.code),
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # ``jsonable_encoder`` is load-bearing. A ``model_validator`` failure
        # carries the raised ``ValueError`` and the raw input values in
        # ``ctx``/``input``; neither is JSON-serialisable, and returning them
        # unchanged made every cross-field validation error a 500. The encoder
        # converts both (dates become ISO strings, the exception becomes an
        # empty object) while leaving FastAPI's own field errors untouched.
        return JSONResponse(
            status_code=422,
            content=error_body(jsonable_encoder(exc.errors()), "VALIDATION_ERROR"),
        )

    @app.exception_handler(OperationalError)
    async def _handle_operational_error(_: Request, exc: OperationalError) -> JSONResponse:
        """Turn SQLite lock contention into a retryable 503 rather than a 500.

        ``BEGIN IMMEDIATE`` waits up to ``busy_timeout`` for the write lock and
        then raises. That is a transient condition -- the request is correct and
        would succeed if retried -- so a 500 misreports it and gives the client
        no guidance. Anything else is a real fault and is re-raised so it is not
        silently swallowed.
        """
        message = str(exc.orig).lower()
        if not any(marker in message for marker in _LOCKED_MARKERS):
            raise exc
        return JSONResponse(
            status_code=503,
            content=error_body(
                "The database is busy. Please retry the request.", "DATABASE_BUSY"
            ),
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(IntegrityError)
    async def _handle_integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        """Last resort for a constraint the service layer did not catch.

        Every rule has a service-level pre-check, so reaching this handler means
        a check was missed -- or two writers interleaved in a way that slipped
        past. A 409 is the honest answer; a 500 would hide an application bug
        behind a generic error. The constraint name is not echoed, since it
        leaks schema detail to the client.
        """
        del exc
        return JSONResponse(
            status_code=409,
            content=error_body(
                "The request conflicts with the current state of the data.",
                "CONSTRAINT_VIOLATION",
            ),
        )
