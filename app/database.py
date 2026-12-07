"""Database engine, session factory, and transaction helpers.

Two concerns are centralised here:

* SQLite needs ``PRAGMA foreign_keys=ON`` on every connection (it is off by
  default) and a ``busy_timeout`` so concurrent writers wait instead of
  failing immediately with "database is locked".
* Mutating endpoints must run as a single **write** transaction. Opening one
  with ``BEGIN IMMEDIATE`` makes SQLite acquire the write lock up front, which
  serialises the read-check-write sequences (overlap checks, status flips,
  balance deductions) that would otherwise race. See ``write_transaction``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base shared by all ORM models."""


def make_engine(database_url: str, *, busy_timeout_ms: int = 5000) -> Engine:
    """Create an engine with the SQLite settings this app relies on."""
    connect_args: dict[str, Any] = {
        # TestClient runs requests in worker threads; SQLite connections are
        # created per request/session, so this is safe and required.
        "check_same_thread": False,
        "timeout": busy_timeout_ms / 1000,
    }
    engine = create_engine(database_url, connect_args=connect_args, future=True)

    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
            cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
        future=True,
    )


@contextmanager
def write_transaction(db: Session) -> Iterator[Session]:
    """Run the enclosed block as one atomic write transaction.

    ``BEGIN IMMEDIATE`` takes SQLite's write lock before the first read, so two
    concurrent requests cannot both observe "no overlap" or "balance is
    sufficient" and then both write. On any exception the whole transaction is
    rolled back -- status changes, balance deductions and any other pending
    writes included -- and the exception propagates.

    The helper defines the atomic unit: if the session already has an active
    transaction (SQLAlchemy begins one implicitly on the first query), it is
    ended first so every write performed inside the block belongs to the same
    ``BEGIN IMMEDIATE`` transaction. Handlers should therefore perform their
    reads inside the block; anything written before it is outside the atomic
    unit and will be discarded.
    """
    if db.in_transaction():
        db.rollback()
    try:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
