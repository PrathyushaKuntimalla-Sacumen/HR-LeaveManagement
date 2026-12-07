"""Aggregate router included by ``create_app``.

Importing this module must not import ``app.main``, or the two would form a
cycle: ``app.main`` imports this, so this imports only the individual routers.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.routers import balances, employees, holidays, leave_requests, leave_types

api_router = APIRouter()
api_router.include_router(employees.router)
api_router.include_router(leave_types.router)
api_router.include_router(holidays.router)
api_router.include_router(balances.router)
api_router.include_router(leave_requests.router)
