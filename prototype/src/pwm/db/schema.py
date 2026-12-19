"""Preserve schema transaction ownership across SQLite tools and the ORM."""

from contextlib import contextmanager

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from pwm.db.errors import IntegrityError
from pwm.db.query import create_table, execute, run_ddl
from pwm.db.transaction import has_transaction, transaction


def ensure_tables(database, *models):
    """Create the selected mapped tables in declaration order on the caller's connection.

    Args:
        database: Current world session or the connection of a standalone profile tool.
        *models: SQLAlchemy mappings for enabled features, ordered by dependency.
    """
    for model in models:
        run_ddl(database, create_table(model))


def fill_membership_ids(database, model, *conditions):
    """Assign missing IDs without renewing existing party or guild memberships.

    Args:
        database: Caller-owned upgrade transaction.
        model: Membership with a persistent identity.
        *conditions: Membership eligibility, excluding pending invitations.

    Raises:
        pwm.db.errors.IntegrityError: At least one eligible row still has no ID.
    """
    field = model.membership_id
    missing = or_(field.is_(None), field == "")
    changes = update(model).where(missing, *conditions).values(membership_id=func.lower(func.hex(func.randomblob(16))))
    execute(database, changes)
    pending = select(field).where(missing, *conditions).limit(1)
    if execute(database, pending).fetchone() is not None:
        raise IntegrityError(f"Missing membership ID in {model.__tablename__}")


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
