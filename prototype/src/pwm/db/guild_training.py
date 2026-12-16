"""Persist personal guild training and the current hall's training switch."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.guild import Guild
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Rank(Base):
    """Earned training follows the role across guilds."""

    __tablename__ = "global_guild_training"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    attribute_index: Mapped[int] = mapped_column(primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank > 0"))


class Addition(Base):
    """The guild's own switch for training availability."""

    __tablename__ = "global_guild_training_additions"

    guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="CASCADE"), primary_key=True)
    is_open: Mapped[int] = mapped_column(CheckConstraint("is_open IN (0, 1)"))


SCHEMA = create_table(Rank)
ADDITION_SCHEMA = create_table(Addition)


def guild_addition_is_open(database, guild_id):
    """Default to open until the guild sets a direction."""
    row = execute(database, select(Addition.is_open).where(Addition.guild_id == guild_id)).fetchone()
    return row is None or bool(row[0])


def set_addition(database, guild_id, opened):
    """Store the guild leader's decision."""
    statement = insert(Addition).values(guild_id=guild_id, is_open=int(opened))
    statement = statement.on_conflict_do_update(
        index_elements=[Addition.guild_id], set_={"is_open": statement.excluded.is_open}
    )
    change_one(database, statement, "Could not save the validated guild training direction")


def personal_rank(database, role_id, index):
    """Return zero before the first purchase of this training attribute."""
    query = select(Rank.rank).where(Rank.role_id == role_id, Rank.attribute_index == index)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else 0


def save_rank(database, role_id, index, rank):
    """Store the purchased rank inside the same transaction as both balances."""
    statement = insert(Rank).values(role_id=role_id, attribute_index=index, rank=rank)
    statement = statement.on_conflict_do_update(
        index_elements=[Rank.role_id, Rank.attribute_index], set_={"rank": statement.excluded.rank}
    )
    change_one(database, statement, "Could not save the validated guild training rank")
