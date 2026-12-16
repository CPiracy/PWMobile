"""Persist one reward receipt per participant in a cleared group instance."""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class CopyReward(Base):
    """The item grant and receipt must commit together."""

    __tablename__ = "global_group_copy_reward_receipts"
    __table_args__ = (
        UniqueConstraint("scene_class", "scene_instance", "character_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scene_class: Mapped[int]
    scene_instance: Mapped[int]
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    item_id: Mapped[int]
    quantity: Mapped[int] = mapped_column(CheckConstraint("quantity > 0"))


SCHEMA = create_table(CopyReward)


def claimed(database, scene, role_id):
    """Check the participant's receipt before changing inventory or mail."""
    receipt = select(CopyReward.id).where(
        CopyReward.scene_class == scene.class_id,
        CopyReward.scene_instance == scene.instance,
        CopyReward.character_id == role_id,
    )
    return execute(database, receipt).fetchone() is not None


def record(database, scene, role_id, reward):
    """Record the exact granted quantity and return the new receipt ID."""
    statement = insert(CopyReward).values(
        scene_class=scene.class_id,
        scene_instance=scene.instance,
        character_id=role_id,
        item_id=reward["item_id"],
        quantity=reward["quantity"],
    )
    return change_one(database, statement, "Could not save group-copy reward receipt").lastrowid
