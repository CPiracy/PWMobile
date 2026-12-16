"""Own one SQLAlchemy session and one SQLite transaction per world operation."""

from contextlib import contextmanager

from sqlalchemy.orm import Session


@contextmanager
def transaction(engine, *, write=False):
    """Acquire the SQLite snapshot or write lock before reading game state.

    Args:
        engine: SQLAlchemy engine of the selected world.
        write: Reserve the single writer before checking game preconditions.

    Yields:
        The active session. Escaping exceptions roll back the entire operation.
    """
    with Session(engine) as session, session.begin():
        session.connection().exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
        yield session
