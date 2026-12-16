"""Map practice pets and the skill books consumed by the tutorial campaign."""

from sqlalchemy import CheckConstraint, ForeignKey, Text, func, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.inventory import BagStack
from pwm.db.query import change_one, execute, named, table_exists
from pwm.db.roles import Role


class Tame(Base):
    """One owned practice pet per role and pet type."""

    __tablename__ = "global_practice_tames"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    data_id: Mapped[int] = mapped_column(CheckConstraint("data_id BETWEEN 1 AND 2147483647"), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    hunger: Mapped[int] = mapped_column(CheckConstraint("hunger BETWEEN 0 AND 2147483647"), server_default="0")
    battle_selected: Mapped[int] = mapped_column(CheckConstraint("battle_selected IN (0, 1)"), server_default="0")
    skill_id: Mapped[str | None] = mapped_column(Text)
    skill_slot: Mapped[str | None] = mapped_column(Text)
    pet_guid: Mapped[int] = mapped_column(unique=True)


def available(database):
    """Campaign-only profiles need neither native pet nor inventory tables."""
    return table_exists(database, Tame.__tablename__) and table_exists(database, BagStack.__tablename__)


def skill_book(database, role, item):
    """Return the first eligible stack in slot order."""
    query = (
        select(BagStack.slot, BagStack.item_id, BagStack.guid, BagStack.bound, BagStack.quantity)
        .where(BagStack.character_id == role, BagStack.item_id == item)
        .order_by(BagStack.slot)
        .limit(1)
    )
    return execute(database, query).fetchone()


def teach(database, role, pet, skill, slot):
    """Record a skill only if the selected pet has an empty skill slot."""
    statement = (
        update(Tame)
        .where(Tame.character_id == role, Tame.data_id == pet, Tame.skill_id.is_(None), Tame.skill_slot.is_(None))
        .values(skill_id=skill, skill_slot=slot)
    )
    change_one(database, statement, "Could not save the practice pet skill")


def skill_view(database, role, data_id):
    """Allow reading older pets before the GUID and battle selection migration."""
    info = func.pragma_table_info(Tame.__tablename__).table_valued("name")
    columns = {row[0] for row in execute(database, select(info.c.name))}
    if not {"skill_id", "skill_slot"} <= columns:
        return None
    query = select(Tame.data_id, Tame.name, Tame.skill_id, Tame.skill_slot).where(Tame.character_id == role)
    if data_id is not None:
        query = query.where(Tame.data_id == data_id)
    if "pet_guid" in columns:
        query = query.order_by(Tame.battle_selected.desc(), Tame.pet_guid)
    return named(database, query.limit(1)).fetchone()
