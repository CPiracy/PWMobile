"""Own one SQLAlchemy session and one SQLite transaction per world operation."""

import sqlite3
from contextlib import contextmanager

from sqlalchemy.orm import Session


class WorldSession(Session):
    """Run existing SQLite writers on the very connection holding the ORM snapshot."""

    def execute(self, statement, params=None, **options):
        """Share unconverted SQLite statements with mapped queries during migration."""
        if isinstance(statement, str):
            connection = self.connection().connection.driver_connection
            return connection.execute(statement, () if params is None else params)
        return super().execute(statement, params, **options)

    def executemany(self, statement, parameters):
        """Keep batches of existing SQLite updates inside the current transaction."""
        return self.connection().connection.driver_connection.executemany(statement, parameters)


def has_transaction(database):
    """Check whether SQLite has actually opened a transaction on this connection."""
    if isinstance(database, Session):
        if not database.is_active or not database.in_transaction():
            return False
        database = database.connection().connection.driver_connection
    return database.in_transaction


@contextmanager
def transaction(engine, *, write=False):
    """Acquire the SQLite snapshot or write lock before reading game state.

    Args:
        engine: SQLAlchemy engine or the caller-owned connection of a standalone SQLite tool.
        write: Reserve the single writer before checking game preconditions.

    Yields:
        The active session. Escaping exceptions roll back the entire operation.
    """
    begin = "BEGIN IMMEDIATE" if write else "BEGIN"
    if isinstance(engine, sqlite3.Connection):
        engine.execute(begin)
        with engine:
            yield engine
        return
    with WorldSession(engine) as session, session.begin():
        session.connection().exec_driver_sql(begin)
        yield session


@contextmanager
def savepoint(database):
    """Allow a rejected sub-operation to leave the surrounding transaction usable.

    Args:
        database: Active world session or offline SQLite connection.

    Yields:
        A callback that discards just the work since the savepoint.
    """
    if isinstance(database, Session):
        with database.begin_nested() as nested:
            yield nested.rollback
        return

    database.execute("SAVEPOINT world_operation")
    try:
        yield lambda: database.execute("ROLLBACK TO world_operation")
    except BaseException:
        if database.in_transaction:
            database.execute("ROLLBACK TO world_operation")
        raise
    finally:
        if database.in_transaction:
            database.execute("RELEASE world_operation")
