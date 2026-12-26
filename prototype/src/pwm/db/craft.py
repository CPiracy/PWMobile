"""Persist gathering deadlines, life skill progress and shared Contribution balances."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, delete, func, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import add_column, change_one, create_table, execute, run_ddl, table_columns, upsert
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
    respawn_announced: Mapped[bool] = mapped_column(server_default="0")


class CraftRanks(Base):
    """Store the independent life skill ranks and their shared spending balance."""

    __tablename__ = "global_craft_ranks"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    gathering: Mapped[int] = mapped_column(CheckConstraint("gathering BETWEEN 0 AND 999"))
    cooking: Mapped[int] = mapped_column(CheckConstraint("cooking BETWEEN 0 AND 999"))
    contribution: Mapped[int] = mapped_column(CheckConstraint("contribution >= 0"))
    product_drug: Mapped[int | None] = mapped_column(CheckConstraint("product_drug BETWEEN 0 AND 999"))
    fishing: Mapped[int | None] = mapped_column(CheckConstraint("fishing BETWEEN 0 AND 999"))
    lucky: Mapped[int | None] = mapped_column(CheckConstraint("lucky BETWEEN 0 AND 999"))


class Contribution(Base):
    """Keep the initial spending balance for characters without a saved skill rank."""

    __tablename__ = "global_craft_contribution"

    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    contribution: Mapped[int] = mapped_column(CheckConstraint("contribution >= 0"))


def initialize_craft(database):
    """Prepare gathering, crafting and skill data without resetting old depleted sources."""
    run_ddl(database, create_table(CraftState))
    run_ddl(database, create_table(DepletedSource))
    columns = table_columns(database, "global_gather_depleted")
    if "ready_at" not in columns:
        add_column(database, DepletedSource.ready_at)
    if "respawn_announced" not in columns:
        add_column(database, DepletedSource.respawn_announced)
    initialize_craft_ranks(database)


def initialize_craft_ranks(database):
    """Allow Contribution rewards without requiring the world to have crafting enabled."""
    run_ddl(database, create_table(CraftRanks))
    columns = table_columns(database, "global_craft_ranks")
    if "product_drug" not in columns:
        add_column(database, CraftRanks.product_drug)
    if "fishing" not in columns:
        add_column(database, CraftRanks.fishing)
    if "lucky" not in columns:
        add_column(database, CraftRanks.lucky)
    run_ddl(database, create_table(Contribution))


def contribution_balance(database, role_id, default):
    """Prefer a skill rank balance, then a standalone deposit, then the starting balance."""
    rank = select(CraftRanks.contribution).where(CraftRanks.role_id == role_id)
    deposit = select(Contribution.contribution).where(Contribution.role_id == role_id)
    query = select(func.coalesce(rank.scalar_subquery(), deposit.scalar_subquery(), default))
    return execute(database, query).fetchone()[0]


def load_ranks(database, role_id, *, with_fishing=False, with_lucky=False):
    """Read persisted skill levels and Contribution.

    Keep the four standard fields stable for older callers, with optional
    skill levels appended in order.

    Args:
        database: Transaction containing current skill ranks.
        role_id: Character whose levels are being read.
        with_fishing: Append the optionally stored fishing rank.
        with_lucky: Append the optionally stored Lucky Star rank.

    Returns:
        The saved rank and balance row or None before the first rank change.
    """
    row = CraftRanks
    fields = (row.gathering, row.cooking, row.product_drug, row.contribution)
    if with_fishing:
        fields += (row.fishing,)
    if with_lucky:
        fields += (row.lucky,)
    query = select(*fields).where(row.role_id == role_id)
    return execute(database, query).fetchone()


def save_craft_contribution(database, role_id, contribution):
    """Update the authoritative Contribution balance without creating skill ranks."""
    if load_ranks(database, role_id) is not None:
        statement = update(CraftRanks).where(CraftRanks.role_id == role_id).values(contribution=contribution)
    else:
        row = upsert(database, Contribution).values(role_id=role_id, contribution=contribution)
        statement = row.on_conflict_do_update(
            index_elements=[Contribution.role_id], set_={"contribution": contribution}
        )
    change_one(database, statement, "Could not save Contribution balance")


def save_ranks(database, role_id, gathering, cooking, potion, contribution, *, fishing=None, lucky=None):
    """Save all ranks before retiring a standalone Contribution deposit.

    Args:
        database: Transaction paying for a rank change.
        role_id: Owner of the new rank.
        gathering: Retained herb-gathering rank.
        cooking: Retained cooking rank.
        potion: Retained alchemy rank.
        contribution: Updated shared Contribution balance.
        fishing: Updated fishing rank, when enabled.
        lucky: Updated Lucky Star rank, when enabled.

    Raises:
        IntegrityError: A rank could not be saved.
    """
    values = dict(gathering=gathering, cooking=cooking, product_drug=potion, contribution=contribution)
    if fishing is not None:
        values["fishing"] = fishing
    if lucky is not None:
        values["lucky"] = lucky
    row = upsert(database, CraftRanks).values(role_id=role_id, **values)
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
    row = upsert(database, CraftState).values(role_id=role_id, **values)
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


def restore_due_sources(database, source, now):
    """Mark elapsed node timers announced and return their room instances.

    Keep the last deadline because the next harvest updates its depletion record.

    Args:
        database: Transaction reserving the respawn announcements.
        source: Configured gathering node, shared by instances of its scene.
        now: World clock used to check the persisted deadlines.

    Returns:
        Instances in which the source has just become available.
    """
    node = DepletedSource
    statement = (
        update(node.__table__)
        .where(
            node.scene_class == source.scene_class,
            node.pos_id == source.pos_id,
            node.point_index == source.index,
            node.ready_at <= now,
            node.respawn_announced.is_(False),
        )
        .values(respawn_announced=True)
        .returning(node.instance)
    )
    return {instance for (instance,) in execute(database, statement)}


def deplete_source(database, source, instance, ready_at):
    """Mark one scene node as harvested and allow its next respawn announcement.

    Args:
        database: Transaction that granted the harvested items.
        source: Configured gathering node.
        instance: Instance in which the source was harvested.
        ready_at: Deadline for the next respawn, or None for permanent depletion.

    Raises:
        IntegrityError: The depletion or new deadline was not stored.
    """
    row = upsert(database, DepletedSource).values(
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
        set_={"ready_at": ready_at, "respawn_announced": False},
    )
    change_one(database, statement, "Could not save gather depletion")
