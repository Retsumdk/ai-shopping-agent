"""Engine and session plumbing.

SQLite is the development and demo database; the schema is PostgreSQL-compatible
(SQLAlchemy types only, no SQLite-only constructs) so a deployment switches the
URL, not the code. ``DATABASE_URL`` selects the database.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DEFAULT_URL = "sqlite:///./shopping_agent.db"


def database_url() -> str:
    """Return the configured database URL (``DATABASE_URL`` or the SQLite default)."""
    return os.environ.get("DATABASE_URL", "").strip() or DEFAULT_URL


def make_engine(url: str | None = None, *, echo: bool = False) -> Engine:
    """Create an engine. SQLite gets the same-thread pool the app needs."""
    resolved = url or database_url()
    connect_args = {"check_same_thread": False} if resolved.startswith("sqlite") else {}
    return create_engine(resolved, echo=echo, future=True, connect_args=connect_args)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """One transaction per unit of work; roll back on any exception."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
