"""Persist the next daily gift available for each role."""

from sqlalchemy import ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class GiftProgress(Base):
    """Count complete bundles only."""

    __tablename__ = "global_new_server_gifts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    claimed: Mapped[int]
    last_day: Mapped[int]


SCHEMA = create_table(GiftProgress)


def progress(database, role_id):
    """Find the count and last day on which a complete gift was granted."""
    query = select(GiftProgress.claimed, GiftProgress.last_day).where(GiftProgress.character_id == role_id)
    return execute(database, query).fetchone()


def mark_claimed(database, role_id, count, day):
    """Advance the count only after every item and currency update succeeded."""
    row = insert(GiftProgress).values(character_id=role_id, claimed=count, last_day=day)
    query = row.on_conflict_do_update(
        index_elements=[GiftProgress.character_id],
        set_={"claimed": row.excluded.claimed, "last_day": row.excluded.last_day},
        where=(GiftProgress.claimed == count - 1) & (GiftProgress.last_day < day),
    )
    change_one(database, query, "Could not save new server gift progress")
