"""Persist independent claims for level records and cumulative milestones."""

from sqlalchemy import ForeignKey, insert, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_table, execute


class RecordClaim(Base):
    """Reward collected for an individual achievement."""

    __tablename__ = "global_achievement_claims"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    record_id: Mapped[int] = mapped_column(primary_key=True)


class PointClaim(Base):
    """Reward collected against a cumulative point threshold."""

    __tablename__ = "global_achievement_point_claims"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    reward_id: Mapped[int] = mapped_column(primary_key=True)


CLAIMS_SCHEMA = create_table(RecordClaim)
POINT_CLAIMS_SCHEMA = create_table(PointClaim)


def claimed_records(database, role_id):
    """Return all achievements already collected by this character."""
    query = select(RecordClaim.record_id).where(RecordClaim.character_id == role_id)
    return {record_id for (record_id,) in execute(database, query)}


def claimed_rewards(database, role_id):
    """Return cumulative milestones in the order expected by the client."""
    query = select(PointClaim.reward_id).where(PointClaim.character_id == role_id).order_by(PointClaim.reward_id)
    return [reward_id for (reward_id,) in execute(database, query)]


def record_claimed(database, role_id, record_id):
    """Check a single record receipt without loading the complete list."""
    query = select(RecordClaim.record_id).filter_by(character_id=role_id, record_id=record_id)
    return execute(database, query).fetchone() is not None


def reward_claimed(database, role_id, reward_id):
    """Check the point milestone receipt before spending any bag capacity."""
    query = select(PointClaim.reward_id).filter_by(character_id=role_id, reward_id=reward_id)
    return execute(database, query).fetchone() is not None


def claim_record(database, role_id, record_id):
    """Require the receipt to commit with the wallet or inventory update."""
    row = insert(RecordClaim).values(character_id=role_id, record_id=record_id)
    change_one(database, row, "Could not save the achievement reward claim")


def claim_reward(database, role_id, reward_id):
    """Require the point receipt to commit with the entire bundle."""
    row = insert(PointClaim).values(character_id=role_id, reward_id=reward_id)
    change_one(database, row, "Could not save the achievement point reward claim")
