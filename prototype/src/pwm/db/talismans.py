"""Persist talisman ownership independently of a profile's display slots."""

from sqlalchemy import ForeignKey, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Activation(Base):
    """One permanent unlock per character and talisman identity."""

    __tablename__ = "global_talismans"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    data_id: Mapped[int] = mapped_column(primary_key=True)


SCHEMA = create_table(Activation)


def owned(database, role_id):
    """Read activated identities before resolving current slot numbers."""
    query = select(Activation.data_id).where(Activation.character_id == role_id)
    return {data_id for (data_id,) in execute(database, query)}


def activate(database, role_id, data_id):
    """Persist the unlock atomically with the shard and wallet debits."""
    row = insert(Activation).values(character_id=role_id, data_id=data_id)
    change_one(database, row, "Talisman activation was not saved")
