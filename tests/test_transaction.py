"""Stage 1: the write-transaction helper commits and rolls back atomically.

Approval correctness depends on this helper (Stage 6), so it is proven here
with a throwaway table rather than deferred.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.database import write_transaction


@pytest.fixture
def session_factory(app):
    with app.state.engine.begin() as conn:
        conn.execute(text("CREATE TABLE probe (id INTEGER PRIMARY KEY, value TEXT)"))
    return app.state.session_factory


def test_write_transaction_commits_on_success(session_factory) -> None:
    with session_factory() as db:
        with write_transaction(db):
            db.execute(text("INSERT INTO probe (value) VALUES ('kept')"))

    with session_factory() as db:
        assert db.execute(text("SELECT COUNT(*) FROM probe")).scalar_one() == 1


def test_write_transaction_rolls_back_on_error(session_factory) -> None:
    class Boom(RuntimeError):
        pass

    with session_factory() as db:
        with pytest.raises(Boom):
            with write_transaction(db):
                db.execute(text("INSERT INTO probe (value) VALUES ('discarded')"))
                raise Boom

    with session_factory() as db:
        assert db.execute(text("SELECT COUNT(*) FROM probe")).scalar_one() == 0


def test_write_transaction_starts_after_a_prior_read(session_factory) -> None:
    with session_factory() as db:
        db.execute(text("SELECT 1"))  # SQLAlchemy begins a transaction here
        with write_transaction(db):
            db.execute(text("INSERT INTO probe (value) VALUES ('after-read')"))

    with session_factory() as db:
        assert db.execute(text("SELECT COUNT(*) FROM probe")).scalar_one() == 1


def test_write_transaction_starts_after_a_prior_write(session_factory) -> None:
    """A stray DML must not break BEGIN IMMEDIATE; the block stays atomic."""
    with session_factory() as db:
        db.execute(text("INSERT INTO probe (value) VALUES ('pre')"))
        with write_transaction(db):
            db.execute(text("INSERT INTO probe (value) VALUES ('in-block')"))

    with session_factory() as db:
        rows = db.execute(text("SELECT value FROM probe ORDER BY id")).scalars().all()
        assert rows == ["in-block"]


def test_write_transaction_rolls_back_partial_work(session_factory) -> None:
    """A later failure must undo earlier writes in the same transaction."""

    class Boom(RuntimeError):
        pass

    with session_factory() as db:
        with pytest.raises(Boom):
            with write_transaction(db):
                db.execute(text("INSERT INTO probe (value) VALUES ('first')"))
                db.execute(text("INSERT INTO probe (value) VALUES ('second')"))
                raise Boom

    with session_factory() as db:
        assert db.execute(text("SELECT COUNT(*) FROM probe")).scalar_one() == 0
