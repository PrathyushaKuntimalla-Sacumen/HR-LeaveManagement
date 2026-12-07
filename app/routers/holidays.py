"""Holiday CRUD.

Holidays are the configurable non-working dates the working-day calculation in
Stage 5 will exclude. Writes are HR-only; every authenticated employee may read
the calendar.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import write_transaction
from app.deps import get_current_employee, get_db, require_hr
from app.errors import ConflictError
from app.models import Employee, Holiday
from app.routers._common import changes, get_or_404
from app.routers._pagination import build_page, paginate, pagination_params
from app.schemas import HolidayCreate, HolidayRead, HolidayUpdate, Page

router = APIRouter(prefix="/holidays", tags=["holidays"])


def _date_in_use(db: Session, holiday_date, *, exclude_id: int | None = None) -> bool:
    query = select(Holiday.id).where(Holiday.date == holiday_date)
    if exclude_id is not None:
        query = query.where(Holiday.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


@router.post("", response_model=HolidayRead, status_code=201)
def create_holiday(
    payload: HolidayCreate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> Holiday:
    """Add a non-working date. HR only."""
    with write_transaction(db):
        if _date_in_use(db, payload.date):
            raise ConflictError(
                f"A holiday already exists on {payload.date.isoformat()}.",
                code="HOLIDAY_EXISTS",
            )
        holiday = Holiday(date=payload.date, name=payload.name)
        db.add(holiday)
        db.flush()
    return holiday


@router.get("", response_model=Page[HolidayRead])
def list_holidays(
    pagination: tuple[int, int] = Depends(pagination_params),
    db: Session = Depends(get_db),
    _: Employee = Depends(get_current_employee),
) -> Page[HolidayRead]:
    """List the holiday calendar in date order, one page at a time."""
    page, page_size = pagination
    query = select(Holiday).order_by(Holiday.date)

    rows, total = paginate(db, query, page=page, page_size=page_size)
    return build_page(rows, total=total, page=page, page_size=page_size)


@router.get("/{holiday_id}", response_model=HolidayRead)
def get_holiday(
    holiday_id: int,
    db: Session = Depends(get_db),
    _: Employee = Depends(get_current_employee),
) -> Holiday:
    """Read one holiday."""
    return get_or_404(db, Holiday, holiday_id, "holiday")


@router.patch("/{holiday_id}", response_model=HolidayRead)
def update_holiday(
    holiday_id: int,
    payload: HolidayUpdate,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> Holiday:
    """Update a holiday. HR only."""
    with write_transaction(db):
        holiday = get_or_404(db, Holiday, holiday_id, "holiday")
        supplied = changes(payload)

        if "date" in supplied and _date_in_use(
            db, supplied["date"], exclude_id=holiday.id
        ):
            raise ConflictError(
                f"A holiday already exists on {supplied['date'].isoformat()}.",
                code="HOLIDAY_EXISTS",
            )

        for field, value in supplied.items():
            setattr(holiday, field, value)
        db.flush()
    return holiday


@router.delete("/{holiday_id}", status_code=204)
def delete_holiday(
    holiday_id: int,
    db: Session = Depends(get_db),
    _: Employee = Depends(require_hr),
) -> None:
    """Delete a holiday. HR only. Nothing references holidays, so this is safe."""
    with write_transaction(db):
        holiday = get_or_404(db, Holiday, holiday_id, "holiday")
        db.delete(holiday)
    return None
