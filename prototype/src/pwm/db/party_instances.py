"""Persist the current shared party instance and its remaining loot."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, delete, func, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.campaign import CampaignState
from pwm.db.party import Member, Party
from pwm.db.query import change_one, create_index, create_table, execute, named, partial_index, run_ddl
from pwm.db.schema import migration


class Instance(Base):
    """Party combat state shared between all current participants."""

    __tablename__ = "party_instances"
    __table_args__ = (CheckConstraint("status IN ('active', 'cleared', 'timeout')"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    party_id: Mapped[int] = mapped_column(ForeignKey(Party.id, ondelete="CASCADE"))
    scene: Mapped[str] = mapped_column(Text)
    deadline: Mapped[int]
    status: Mapped[str] = mapped_column(Text)
    phase: Mapped[str] = mapped_column(Text)
    monsters: Mapped[str] = mapped_column(Text)


class Loot(Base):
    """Ground item tied to an instance rather than an individual member."""

    __tablename__ = "party_loot"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    instance_id: Mapped[str] = mapped_column(ForeignKey(Instance.id, ondelete="CASCADE"))
    item: Mapped[str] = mapped_column(Text)
    x: Mapped[int]
    z: Mapped[int]


_SCHEMA = (
    create_table(Instance),
    create_index(
        partial_index("active_instance_by_party", Instance.party_id, unique=True, where=Instance.status == "active")
    ),
    create_table(Loot),
    create_index(Index("loot_by_instance", Loot.instance_id)),
)


def initialize(database):
    """Create the shared instance and loot tables.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        for statement in _SCHEMA:
            run_ddl(database, statement)


def active(database, instance_id, party_id, now):
    """Check that the party still owns the same active room at the given time."""
    query = select(Instance.id).where(
        Instance.id == instance_id, Instance.party_id == party_id, Instance.status == "active", Instance.deadline > now
    )
    return execute(database, query).fetchone() is not None


def current(database, party_id, now):
    """Expire a previous room before deciding whether its party may open a fresh one."""
    expired = update(Instance).where(
        Instance.party_id == party_id, Instance.status == "active", Instance.deadline <= now
    )
    execute(database, expired.values(status="timeout"))
    query = select(Instance.__table__).where(Instance.party_id == party_id, Instance.status == "active")
    return named(database, query).fetchone()


def eligible(database, party_id, scene):
    """Count members at the source portal outside any existing dungeon."""
    query = (
        select(func.count())
        .select_from(Member)
        .join(CampaignState, CampaignState.character_id == Member.character_id)
        .where(
            Member.party_id == party_id,
            func.json_extract(CampaignState.state, "$.scene") == scene,
            func.json_extract(CampaignState.state, "$.instance").is_(None),
        )
    )
    return execute(database, query).fetchone()[0]


def create(database, instance_id, party_id, scene, deadline, phase, monsters):
    """Open one active instance for this party."""
    statement = insert(Instance).values(
        id=instance_id,
        party_id=party_id,
        scene=scene,
        deadline=deadline,
        status="active",
        phase=phase,
        monsters=monsters,
    )
    change_one(database, statement, "Could not save the party instance")


def save_combat(database, instance_id, phase, status, monsters):
    """Update shared health and phase together."""
    statement = update(Instance).where(Instance.id == instance_id).values(status=status, phase=phase, monsters=monsters)
    change_one(database, statement, "Could not save shared combat state")


def add_loot(database, drop_id, instance_id, item, x, z):
    """Publish a shared item in the same transaction as combat resolution."""
    statement = insert(Loot).values(id=drop_id, instance_id=instance_id, item=item, x=x, z=z)
    change_one(database, statement, "Could not save the party loot")


def loot(database, instance_id):
    """List unclaimed items in stable order."""
    query = select(Loot.id, Loot.item, Loot.x, Loot.z).where(Loot.instance_id == instance_id).order_by(Loot.id)
    return named(database, query)


def remove_loot(database, drop_id):
    """Reject pickup if another player already claimed the drop."""
    change_one(database, delete(Loot).where(Loot.id == drop_id), "Could not remove the party loot")


def shared(database, instance_id, character_id):
    """Read shared state only for current members of the owning party."""
    query = (
        select(Instance.party_id, Instance.scene, Instance.status, Instance.phase, Instance.deadline, Instance.monsters)
        .join(Member, Member.party_id == Instance.party_id)
        .where(Instance.id == instance_id, Member.character_id == character_id)
    )
    return named(database, query).fetchone()


def expire(database, instance_id):
    """Persist the timeout seen by a current member."""
    execute(database, update(Instance).where(Instance.id == instance_id).values(status="timeout"))
