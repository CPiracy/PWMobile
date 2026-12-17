"""Preserve schema transaction ownership across SQLite tools and the ORM."""

from contextlib import contextmanager

from sqlalchemy.orm import Session

from pwm.db.query import run_ddl
from pwm.db.transaction import has_transaction, transaction


@contextmanager
def migration(database):
    """Reuse an open SQLite transaction and only commit one owned by an offline call.

    SQLite in legacy transaction mode does not start a transaction for DDL.
    A plain SQLAlchemy session therefore needs a physical BEGIN before its
    first schema statement. The session owner remains responsible for commit.
    """
    if isinstance(database, Session):
        database.connection()
        if not has_transaction(database):
            run_ddl(database, "BEGIN IMMEDIATE")
    elif not has_transaction(database):
        with transaction(database, write=True):
            yield
        return
    yield
