"""Prevent resale until restrictions on the transferred stack or mail expire."""

from sqlalchemy import CheckConstraint, case, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.migrations.relisting import allow_relisting as allow_relisting
from pwm.db.query import change_one, create_table, execute, table_exists, upsert


class Restriction(Base):
    """Deadline attached to an inventory stack or its pending mail."""

    __tablename__ = "global_resale_deadlines"

    kind: Mapped[str] = mapped_column(CheckConstraint("kind IN ('mail', 'stack')"), primary_key=True)
    guid: Mapped[int] = mapped_column(primary_key=True)
    available_at: Mapped[int]


SCHEMA = create_table(Restriction)


def deadline(database, guid, *, kind="stack"):
    """Read the deadline for a named object, including in profiles without a market."""
    if not table_exists(database, Restriction.__tablename__):
        return 0
    query = select(Restriction.available_at).where(Restriction.kind == kind, Restriction.guid == guid)
    row = execute(database, query).fetchone()
    return row[0] if row else 0


def restrict(database, guid, available_at, *, kind="stack"):
    """Retain the latest restriction when quantities are combined."""
    if not available_at:
        return
    row = upsert(database, Restriction).values(kind=kind, guid=guid, available_at=available_at)
    later = case(
        (Restriction.available_at < row.excluded.available_at, row.excluded.available_at),
        else_=Restriction.available_at,
    )
    query = row.on_conflict_do_update(
        index_elements=[Restriction.kind, Restriction.guid],
        set_={"available_at": later},
    )
    change_one(database, query, "Could not save the resale deadline")
