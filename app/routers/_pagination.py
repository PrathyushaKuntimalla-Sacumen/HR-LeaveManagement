"""Shared pagination parameters and helpers.

Every list endpoint takes ``page`` and ``page_size`` and returns a ``Page[T]``.
Centralising the bounds keeps them identical everywhere and means a change to
the maximum page size happens in one place.

``Page`` is a *response* envelope. An out-of-range ``page`` is not an error --
there is simply nothing on it -- so the reply is an empty ``items`` list rather
than a 404. Returning 404 would make "you are past the end" indistinguishable
from "no such endpoint".
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TypeVar

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.schemas import Page

T = TypeVar("T")

#: Largest page a client may request. Bounded so one call cannot pull the whole
#: table into memory.
MAX_PAGE_SIZE = 100


def pagination_params(
    page: int = Query(default=1, ge=1, description="1-based page number"),
    page_size: int = Query(
        default=20,
        ge=1,
        le=MAX_PAGE_SIZE,
        description=f"Items per page (max {MAX_PAGE_SIZE})",
    ),
) -> tuple[int, int]:
    """FastAPI dependency returning ``(page, page_size)``."""
    return page, page_size


def paginate(
    db: Session,
    query: Select[Any],
    *,
    page: int,
    page_size: int,
) -> tuple[list[Any], int]:
    """Return one page of ``query`` and the unpaginated total.

    The count and the slice share the same filtered query, so the total always
    describes the rows the caller is asking about, not the whole table. Both
    statements run against one session inside the request, which is read-only
    and needs no explicit transaction.
    """
    total = db.scalar(
        select(func.count()).select_from(query.order_by(None).subquery())
    )
    total = int(total or 0)
    rows = list(db.scalars(query.offset((page - 1) * page_size).limit(page_size)))
    return rows, total


def build_page(
    items: Sequence[T], *, total: int, page: int, page_size: int
) -> Page[T]:
    """Wrap a page of rows in the envelope."""
    return Page.of(list(items), total=total, page=page, page_size=page_size)
