"""Persist one qualifying activity receipt for each completed party visit."""

from sqlalchemy import ForeignKey, func, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import execute, upsert
from pwm.db.roles import Role


class ClearReceipt(Base):
    """A role's successful participation in one registered dungeon instance."""

    __tablename__ = "global_dungeon_clear_receipts"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    instance: Mapped[int] = mapped_column(primary_key=True)
    activity_id: Mapped[int]
    day: Mapped[int]


def counts(database, role_id, mission_id, day):
    """Count qualifying visit results independently by activity family."""
    record = ClearReceipt
    statement = (
        select(record.activity_id, func.count())
        .filter_by(character_id=role_id, mission_id=mission_id, day=day)
        .group_by(record.activity_id)
    )
    return dict(execute(database, statement).all())


def record_clear(database, role_id, mission_id, instance, activity_id, day):
    """Store a different room once, independently of other participants."""
    values = dict(character_id=role_id, mission_id=mission_id, instance=instance, activity_id=activity_id, day=day)
    statement = upsert(database, ClearReceipt.__table__).values(values).on_conflict_do_nothing()
    return execute(database, statement).rowcount == 1
