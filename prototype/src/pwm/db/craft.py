"""Persist gathering deadlines, life skill progress and shared Contribution balances."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, delete, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class CraftState(Base):
    """Track vigor and completed operations for one character."""

    __tablename__ = "global_craft_roles"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    vigor: Mapped[int] = mapped_column(CheckConstraint("vigor >= 0"))
    gathered: Mapped[int] = mapped_column(CheckConstraint("gathered >= 0"))
    made: Mapped[int] = mapped_column(CheckConstraint("made >= 0"))


class DepletedSource(Base):
    """Record a depleted node in one scene instance. A null deadline means no respawn."""

    __tablename__ = "global_gather_depleted"

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    instance: Mapped[int] = mapped_column(primary_key=True)
    pos_id: Mapped[int] = mapped_column(primary_key=True)
    point_index: Mapped[int] = mapped_column(primary_key=True)
    ready_at: Mapped[float | None] = mapped_column(REAL)


class CraftRanks(Base):
    """Store the independent life skill ranks and their shared spending balance."""

    __tablename__ = "global_craft_ranks"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    gathering: Mapped[int] = mapped_column(CheckConstraint("gathering BETWEEN 0 AND 999"))
    cooking: Mapped[int] = mapped_column(CheckConstraint("cooking BETWEEN 0 AND 999"))
    contribution: Mapped[int] = mapped_column(CheckConstraint("contribution >= 0"))
    product_drug: Mapped[int | None] = mapped_column(CheckConstraint("product_drug BETWEEN 0 AND 999"))


class Contribution(Base):
    """Keep the initial spending balance for characters without a saved skill rank."""

    __tablename__ = "global_craft_contribution"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    contribution: Mapped[int] = mapped_column(CheckConstraint("contribution >= 0"))


def initialize_craft(database):
    """Prepare gathering, crafting and skill data without resetting old depleted sources."""
    database.execute(create_table(CraftState))
    database.execute(create_table(DepletedSource))
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_gather_depleted)")}
    if "ready_at" not in columns:
        database.execute("ALTER TABLE global_gather_depleted ADD COLUMN ready_at REAL")
    initialize_craft_ranks(database)


def initialize_craft_ranks(database):
    """Allow Contribution rewards without requiring the world to have crafting enabled."""
    database.execute(create_table(CraftRanks))
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_craft_ranks)")}
    if "product_drug" not in columns:
        database.execute(
            "ALTER TABLE global_craft_ranks ADD COLUMN product_drug INTEGER CHECK (product_drug BETWEEN 0 AND 999)"
        )
    database.execute(create_table(Contribution))


def contribution_balance(database, role_id, default):
    """Prefer a skill rank balance, then a standalone deposit, then the starting balance."""
    rank = select(CraftRanks.contribution).where(CraftRanks.role_id == role_id)
    deposit = select(Contribution.contribution).where(Contribution.role_id == role_id)
    query = select(func.coalesce(rank.scalar_subquery(), deposit.scalar_subquery(), default))
    return execute(database, query).fetchone()[0]


def load_ranks(database, role_id):
    """Read persisted skill levels and Contribution, or None before the first rank change."""
    row = CraftRanks
    query = select(row.gathering, row.cooking, row.product_drug, row.contribution).where(row.role_id == role_id)
    return execute(database, query).fetchone()


def save_craft_contribution(database, role_id, contribution):
    """Update the authoritative Contribution balance without creating skill ranks."""
    if load_ranks(database, role_id) is not None:
        statement = update(CraftRanks).where(CraftRanks.role_id == role_id).values(contribution=contribution)
    else:
        row = insert(Contribution).values(role_id=role_id, contribution=contribution)
        statement = row.on_conflict_do_update(
            index_elements=[Contribution.role_id], set_={"contribution": contribution}
        )
    change_one(database, statement, "Could not save Contribution balance")


def save_ranks(database, role_id, gathering, cooking, potion, contribution):
    """Save all ranks before retiring a standalone Contribution deposit."""
    values = dict(gathering=gathering, cooking=cooking, product_drug=potion, contribution=contribution)
    row = insert(CraftRanks).values(role_id=role_id, **values)
    statement = row.on_conflict_do_update(index_elements=[CraftRanks.role_id], set_=values)
    change_one(database, statement, "Could not save craft ranks")
    execute(database, delete(Contribution).where(Contribution.role_id == role_id))


def craft_state(database, role_id, starting_vigor):
    """Read vigor and action counts or use the initial state for a new character."""
    query = select(CraftState.vigor, CraftState.gathered, CraftState.made).where(CraftState.role_id == role_id)
    state = execute(database, query).fetchone()
    return tuple(state) if state is not None else (starting_vigor, 0, 0)


def save_craft_state(database, role_id, state):
    """Update vigor and counters in the transaction that granted the items."""
    vigor, gathered, made = state
    values = dict(vigor=vigor, gathered=gathered, made=made)
    row = insert(CraftState).values(role_id=role_id, **values)
    statement = row.on_conflict_do_update(index_elements=[CraftState.role_id], set_=values)
    change_one(database, statement, "Could not save craft state")


def source_available(database, source, instance, now):
    """Permit gathering on an unused node or at and after its respawn deadline."""
    node = DepletedSource
    query = select(node.pos_id).where(
        node.scene_class == source.scene_class,
        node.instance == instance,
        node.pos_id == source.pos_id,
        node.point_index == source.index,
        or_(node.ready_at.is_(None), node.ready_at > now),
    )
    return execute(database, query).fetchone() is None


def deplete_source(database, source, instance, ready_at):
    """Mark one scene node as harvested, with an optional respawn time."""
    row = insert(DepletedSource).values(
        scene_class=source.scene_class,
        instance=instance,
        pos_id=source.pos_id,
        point_index=source.index,
        ready_at=ready_at,
    )
    statement = row.on_conflict_do_update(
        index_elements=[
            DepletedSource.scene_class,
            DepletedSource.instance,
            DepletedSource.pos_id,
            DepletedSource.point_index,
        ],
        set_={"ready_at": ready_at},
    )
    change_one(database, statement, "Could not save gather depletion")
