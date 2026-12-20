"""Own one storage transaction per world operation."""

import sqlite3
from contextlib import ExitStack, contextmanager

from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session


class PoolExhausted(sqlite3.OperationalError):
    """No connection became available before the checkout deadline."""


def write_contention(error, *, include_locked=True):
    """Recognize pool timeouts and transient SQLite lock conflicts.

    Args:
        error: Operation failure raised by the storage driver.
        include_locked: Treat conflicts on the same connection or a shared cache as
            recoverable. Movement retries only contention with a different connection.

    Returns:
        True if this operation can handle the reported lock conflict.
    """
    if isinstance(error, PoolExhausted):
        return True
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

    Concurrent game writers briefly queue before checking out a connection.
    A delayed writer falls back to SQLite arbitration to bound the local wait.
    Independent reads still use separate snapshots.

    Args:
        engine: Account store, SQLAlchemy engine or standalone SQLite connection.
        write: Reserve the single writer before checking game preconditions.

    Yields:
        The active session. Escaping exceptions roll back the entire operation.

    Raises:
        sqlite3.OperationalError: The pool or database cannot serve the request in time.
    """
    from pwm.db.accounts import Accounts

    if isinstance(engine, sqlite3.Connection):
        engine.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        with engine:
            yield engine
        return
    with ExitStack() as stack:
        if isinstance(engine, Accounts):
            gate = engine.write_lock
            if write and gate is not None and gate.acquire(timeout=1):
                stack.callback(gate.release)
            engine = engine.engine
        session = stack.enter_context(Session(engine))
        stack.enter_context(session.begin())
        try:
            if write:
                ensure_write_transaction(session)
            elif engine.dialect.name == "sqlite":
                session.connection().exec_driver_sql("BEGIN")
        except PoolTimeout as error:
            raise PoolExhausted("Game database pool exhausted") from error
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
