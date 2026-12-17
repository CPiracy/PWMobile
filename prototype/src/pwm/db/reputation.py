"""Persist the total and latest daily item reputation in one row per role."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Reputation(Base):
    """Cumulative reputation and the last credited day's item counter."""

    __tablename__ = "global_reputation"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    total: Mapped[int] = mapped_column(CheckConstraint("total BETWEEN 0 AND 2147483647"))
    day: Mapped[int]
    items: Mapped[int] = mapped_column(CheckConstraint("items BETWEEN 0 AND total"))


SCHEMA = create_table(Reputation)


def counters(database, role_id):
    """Read the recorded totals before applying the world's reset boundary."""
    query = select(Reputation.total, Reputation.day, Reputation.items).where(Reputation.character_id == role_id)
    return execute(database, query).fetchone()


def save(database, role_id, total, day, items):
    """Save both counters in the transaction consuming the item stack."""
    row = insert(Reputation).values(character_id=role_id, total=total, day=day, items=items)
    statement = row.on_conflict_do_update(
        index_elements=[Reputation.character_id],
        set_={"total": row.excluded.total, "day": row.excluded.day, "items": row.excluded["items"]},
    )
    change_one(database, statement, "Reputation was not saved")
