"""Database engine and transaction helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_database_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Create a small connection pool suitable for an 8 GB development laptop."""

    return create_engine(
        database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
    )


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """Commit a unit of work or roll it back on failure."""

    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

