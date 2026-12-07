"""Small helpers shared by the Stage 4 routers.

``changes`` exists because Pydantic cross-field validators are deliberately
avoided until ``app/errors.py`` serialises validator errors correctly: a
``model_validator`` raising ``ValueError`` currently reaches the client as a 500
instead of a 422. Empty and null-only PATCH bodies are therefore rejected here,
in the router, with a 400. Stage 5 fixes that handler and may move this check
into the schemas.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.errors import BadRequestError, NotFoundError


def changes(
    payload: Any, *, nullable: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """Return the fields a PATCH body actually set.

    ``exclude_unset`` is what makes a partial update distinguishable from an
    explicit ``null``: only fields the client named appear in the result.
    """
    supplied: dict[str, Any] = payload.model_dump(exclude_unset=True)
    if not supplied:
        raise BadRequestError(
            "The request body must set at least one field.",
            code="EMPTY_UPDATE",
        )

    nulls = sorted(
        name for name, value in supplied.items() if value is None and name not in nullable
    )
    if nulls:
        raise BadRequestError(
            f"These fields cannot be null: {', '.join(nulls)}.",
            code="NULL_FIELD",
        )
    return supplied


def get_or_404(db: Session, model: Any, identifier: int, label: str) -> Any:
    """Load ``model`` by primary key, or raise the standard 404."""
    row = db.get(model, identifier)
    if row is None:
        raise NotFoundError(f"No {label} exists with id {identifier}.")
    return row
