"""Persist the original guild and the unbound stacks that it owns."""

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import create_table, execute


class Guild(Base):
    """One named guild per founding character."""

    __tablename__ = "local_guilds"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    leader_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), unique=True)


class GuildStack(Base):
    """A stored stack prevents removal of its owning guild."""

    __tablename__ = "global_guild_storage"
    __table_args__ = (UniqueConstraint("guild_id", "slot"),)

    guid: Mapped[int] = mapped_column(CheckConstraint("guid > 0"), primary_key=True)
    guild_id: Mapped[int] = mapped_column(ForeignKey(Guild.id, ondelete="RESTRICT"))
    slot: Mapped[int] = mapped_column(CheckConstraint("slot >= 0"))
    item_id: Mapped[int] = mapped_column(CheckConstraint("item_id BETWEEN 1 AND 2147483647"))
    bound: Mapped[int] = mapped_column(CheckConstraint("bound = 0"))
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity BETWEEN 1 AND 2147483647"))


GUILD_SCHEMA = create_table(Guild)
GUILD_STORAGE_SCHEMA = create_table(GuildStack)


def guild_exists(database, guild_id):
    """Check that the guild receiving an award has not disbanded."""
    return execute(database, select(Guild.id).where(Guild.id == guild_id)).fetchone() is not None
