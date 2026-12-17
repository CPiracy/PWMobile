"""Preserve schema transaction ownership across SQLite tools and the ORM."""

from contextlib import contextmanager

from sqlalchemy.orm import Session

from pwm.db.query import create_table, run_ddl
from pwm.db.transaction import has_transaction, transaction


def ensure_tables(database, *models):
    """Create the selected mapped tables in declaration order on the caller's connection.

    Args:
        database: Current world session or the connection of a standalone profile tool.
        *models: SQLAlchemy mappings for enabled features, ordered by dependency.
    """
    for model in models:
        run_ddl(database, create_table(model))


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
