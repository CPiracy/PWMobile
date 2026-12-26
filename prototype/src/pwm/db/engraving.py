"""Persist engraving on a character's equipment slots."""

from sqlalchemy import CheckConstraint, ForeignKey, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, execute, upsert


class EngravingSlot(Base):
    """One independently trained attribute on an equipment slot."""

    __tablename__ = "global_engraving_slot"

    character_id: Mapped[int] = mapped_column(
        ForeignKey("global_roles.character_id", ondelete="CASCADE"), primary_key=True
    )
    equipment_slot: Mapped[int] = mapped_column(CheckConstraint("equipment_slot >= 0"), primary_key=True)
    attribute_id: Mapped[int] = mapped_column(CheckConstraint("attribute_id > 0"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank >= 0"))
    experience: Mapped[int] = mapped_column(CheckConstraint("experience >= 0"))


def slot_progress(database, role_id):
    """Load each saved slot attribute's rank and experience."""
    rows = execute(
        database,
        select(EngravingSlot.equipment_slot, EngravingSlot.attribute_id, EngravingSlot.rank, EngravingSlot.experience)
        .where(EngravingSlot.character_id == role_id)
        .order_by(EngravingSlot.equipment_slot, EngravingSlot.attribute_id),
    )
    return {(slot, attribute): (rank, experience) for slot, attribute, rank, experience in rows}


def save_progress(database, role_id, slot, attribute, rank, experience):
    """Write a trained attribute before committing its material cost."""
    statement = upsert(database, EngravingSlot).values(
        character_id=role_id, equipment_slot=slot, attribute_id=attribute, rank=rank, experience=experience
    )
    statement = statement.on_conflict_do_update(
        index_elements=[EngravingSlot.character_id, EngravingSlot.equipment_slot, EngravingSlot.attribute_id],
        set_={"rank": rank, "experience": experience},
    )
    change_one(database, statement, "Could not save engraving progress")
