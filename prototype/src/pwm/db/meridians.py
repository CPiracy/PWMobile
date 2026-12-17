"""Store per-character manual learning, progression and meridian nodes."""

from sqlalchemy import CheckConstraint, ForeignKey, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class ManualKey:
    """Identify a character's manual across all stages of progression."""

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    manual_id: Mapped[int] = mapped_column(primary_key=True)


class ManualPoints(ManualKey, Base):
    """Unspent points collected from manual pages."""

    __tablename__ = "global_manual_points"

    points: Mapped[int] = mapped_column(CheckConstraint("points BETWEEN 0 AND 300"), sort_order=1)


class Node(ManualKey, Base):
    """One permanently activated slot on a particular manual."""

    __tablename__ = "global_meridian_nodes"

    slot_id: Mapped[int] = mapped_column(primary_key=True, sort_order=1)


class Rank(ManualKey, Base):
    """Saved upgrades beyond the initial rank."""

    __tablename__ = "global_meridian_manual_ranks"

    level: Mapped[int] = mapped_column(CheckConstraint("level BETWEEN 2 AND 5"), sort_order=1)


class Learned(ManualKey, Base):
    """Manual learned independently of node activation."""

    __tablename__ = "global_meridian_manual_learned"


SCHEMA = create_table(Node)
PAGE_SCHEMA = create_table(ManualPoints)
MANUAL_RANK_SCHEMA = create_table(Rank)
MANUAL_LEARNING_SCHEMA = create_table(Learned)


def rank(database, role_id, manual_id):
    """Read an upgraded rank, if recorded."""
    query = select(Rank.level).filter_by(character_id=role_id, manual_id=manual_id)
    row = execute(database, query).fetchone()
    return row[0] if row else None


def learned(database, role_id, manual_id):
    """Accept legacy activations that predate the separate learning table."""
    key = dict(character_id=role_id, manual_id=manual_id)
    saved = select(Learned.character_id).filter_by(**key)
    nodes = select(Node.character_id).filter_by(**key)
    return execute(database, saved.union_all(nodes).limit(1)).fetchone() is not None


def active_slots(database, role_id, manual_id):
    """Return all activated slots, including those absent from the current profile."""
    query = select(Node.slot_id).filter_by(character_id=role_id, manual_id=manual_id)
    return {slot for (slot,) in execute(database, query)}


def points(database, role_id, manual_id):
    """Read the unspent page balance or zero for a fresh manual."""
    query = select(ManualPoints.points).filter_by(character_id=role_id, manual_id=manual_id)
    row = execute(database, query).fetchone()
    return row[0] if row else 0


def credit_points(database, role_id, manual_id, count):
    """Accumulate collected points in the transaction consuming the pages."""
    credit = insert(ManualPoints).values(character_id=role_id, manual_id=manual_id, points=count)
    statement = credit.on_conflict_do_update(
        index_elements=[ManualPoints.character_id, ManualPoints.manual_id],
        set_={"points": ManualPoints.points + credit.excluded.points},
    )
    change_one(database, statement, "Manual point credit was skipped")


def spend_points(database, role_id, manual_id, cost):
    """Debit a manual only if enough points remain."""
    statement = (
        update(ManualPoints.__table__)
        .where(ManualPoints.character_id == role_id, ManualPoints.manual_id == manual_id, ManualPoints.points >= cost)
        .values(points=ManualPoints.points - cost)
    )
    return execute(database, statement).rowcount == 1


def activate_node(database, role_id, manual_id, slot_id):
    """Record an activation in the transaction spending its material."""
    row = insert(Node).values(character_id=role_id, manual_id=manual_id, slot_id=slot_id)
    change_one(database, row, "Could not save the validated meridian activation")


def learn(database, role_id, manual_id):
    """Require the initial learning record to persist with the corresponding debit."""
    row = insert(Learned).values(character_id=role_id, manual_id=manual_id)
    change_one(database, row, "Could not save the learned meridian manual")


def set_rank(database, role_id, manual_id, level):
    """Record the first or a subsequent upgrade in the current transaction."""
    row = insert(Rank).values(character_id=role_id, manual_id=manual_id, level=level)
    statement = row.on_conflict_do_update(
        index_elements=[Rank.character_id, Rank.manual_id], set_={"level": row.excluded.level}
    )
    change_one(database, statement, "Could not save the validated manual level")
