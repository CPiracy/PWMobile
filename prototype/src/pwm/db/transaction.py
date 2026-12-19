"""Own one storage transaction per world operation."""

import sqlite3
from contextlib import contextmanager

from sqlalchemy.orm import Session


def write_contention(error, *, include_locked=True):
    """Recognize transient write conflicts even when SQLite reports an extended code.

    Args:
        error: Operation failure raised by the storage driver.
        include_locked: Treat conflicts on the same connection or a shared cache as
            recoverable. Movement retries only contention with a different connection.

    Returns:
        True if this operation can handle the reported lock conflict.
    """
    primary = getattr(error, "sqlite_errorcode", 0) & 0xFF
    return primary == sqlite3.SQLITE_BUSY or (include_locked and primary == sqlite3.SQLITE_LOCKED)


def has_transaction(database):
    """Check the active unit of work, including physical transaction state on SQLite."""
    if isinstance(database, Session):
        if not database.is_active or not database.in_transaction():
            return False
        if database.get_bind().dialect.name != "sqlite":
            return True
        database = database.connection().connection.driver_connection
    return database.in_transaction


def ensure_write_transaction(session):
    """Start SQLite writes before a savepoint or schema change can commit independently.

    Args:
        session: SQLAlchemy session whose owner will commit or roll back.
    """
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


@contextmanager
def transaction(engine, *, write=False):
    """Acquire the SQLite snapshot or write lock before reading game state.

    Args:
        engine: Account store, SQLAlchemy engine or standalone SQLite connection.
        write: Reserve the single writer before checking game preconditions.

    Yields:
        The active session. Escaping exceptions roll back the entire operation.
    """
    from pwm.db.accounts import Accounts

    if isinstance(engine, Accounts):
        engine = engine.engine
    begin = "BEGIN IMMEDIATE" if write else "BEGIN"
    if isinstance(engine, sqlite3.Connection):
        engine.execute(begin)
        with engine:
            yield engine
        return
    with Session(engine) as session, session.begin():
        if write:
            ensure_write_transaction(session)
        elif engine.dialect.name == "sqlite":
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
        ensure_write_transaction(database)
        with database.begin_nested() as nested:
            yield nested.rollback
        return

    if not database.in_transaction and database.isolation_level is not None:
        database.execute("BEGIN IMMEDIATE")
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
