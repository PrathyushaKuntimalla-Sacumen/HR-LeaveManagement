"""Application factory and ASGI entry point.

``create_app`` takes settings explicitly so tests can point at a temporary
database; ``app`` is the module-level instance used by uvicorn.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from sqlalchemy import Engine

from app import models  # noqa: F401  (registers tables on Base.metadata)
from app.config import APP_DESCRIPTION, APP_TITLE, APP_VERSION, Settings
from app.database import Base, make_engine, make_session_factory
from app.errors import install_error_handlers
from app.routers import api_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    engine: Engine = make_engine(
        settings.database_url, busy_timeout_ms=settings.sql_busy_timeout_ms
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        Base.metadata.create_all(bind=engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title=APP_TITLE,
        version=APP_VERSION,
        description=APP_DESCRIPTION,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    install_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
