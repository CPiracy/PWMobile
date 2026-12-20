"""Persist Practice ranks, stage ownership and charge attempts."""

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, delete, insert, literal, select, text, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import add_column, change_one, create_table, execute, run_ddl, table_columns, upsert
from pwm.db.roles import Role, Stats


class Rank(Base):
    """The purchased level of one Practice node."""

    __tablename__ = "global_practice_ranks"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    node_id: Mapped[int] = mapped_column(CheckConstraint("node_id BETWEEN 1 AND 2147483647"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank BETWEEN 1 AND 2147483647"), server_default=text("1"))


class Charge(Base):
    """Unused percentage points for one stage on a learned node."""

    __tablename__ = "global_practice_charges"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "node_id"], [Rank.character_id, Rank.node_id], ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(primary_key=True)
    stage: Mapped[int] = mapped_column(primary_key=True)
    chance: Mapped[int] = mapped_column(CheckConstraint("chance BETWEEN 1 AND 100"))


class Breakthrough(Base):
    """A completed stage under its selected Practice node."""

    __tablename__ = "global_practice_breakthroughs"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "node_id"], [Rank.character_id, Rank.node_id], ondelete="CASCADE"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(primary_key=True)
    stage: Mapped[int] = mapped_column(CheckConstraint("stage BETWEEN 1 AND 2147483647"), primary_key=True)


class OpenStage(Base):
    """The character has opened the corresponding native breakthrough panel."""

    __tablename__ = "global_practice_open_breakthroughs"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    stage: Mapped[int] = mapped_column(primary_key=True)


PRACTICE_SCHEMA = create_table(Rank)
CHARGE_SCHEMA = create_table(Charge)
BREAKTHROUGH_SCHEMA = create_table(Breakthrough)
OPEN_BREAKTHROUGH_SCHEMA = create_table(OpenStage)


def ensure_practice_schema(database):
    """Give every existing learned node rank one on a legacy upgrade."""
    run_ddl(database, PRACTICE_SCHEMA)
    if "rank" not in table_columns(database, Rank.__tablename__):
        add_column(database, Rank.rank)


def node_rank(database, role_id, node_id):
    """Return zero for an unlearned node."""
    row = execute(database, select(Rank.rank).where(Rank.character_id == role_id, Rank.node_id == node_id)).fetchone()
    return row[0] if row else 0


def learned_nodes(database, role_id):
    """Read all persisted ranks by node ID, including earlier profiles."""
    rows = execute(database, select(Rank.node_id, Rank.rank).where(Rank.character_id == role_id))
    return dict(rows.fetchall())


def advance_rank(database, role_id, node_id, current, max_hp_bonus):
    """Increase a known rank only once and update maximum health in the same transaction."""
    if current:
        change = (
            update(Rank.__table__)
            .where(Rank.character_id == role_id, Rank.node_id == node_id, Rank.rank == current)
            .values(rank=current + 1)
        )
    else:
        change = insert(Rank.__table__).values(character_id=role_id, node_id=node_id)
    change_one(database, change, "Could not save Practice rank")
    if max_hp_bonus:
        growth = update(Stats.__table__).where(Stats.character_id == role_id).values(max_hp=Stats.max_hp + max_hp_bonus)
        change_one(database, growth, "Could not save Practice maximum health")


def opened(database, role_id, stage):
    """Check that the server has retained this character's confirmation."""
    row = select(OpenStage.stage).where(OpenStage.character_id == role_id, OpenStage.stage == stage)
    return execute(database, row).fetchone() is not None


def open_stage(database, role_id, stage):
    """Keep a single open record across duplicate client requests."""
    row = upsert(database, OpenStage.__table__).values(character_id=role_id, stage=stage)
    execute(database, row.on_conflict_do_nothing(index_elements=["character_id", "stage"]))


def completed(database, role_id, stage, nodes=None):
    """Check any completed node or restrict to the configured set of candidates."""
    row = select(Breakthrough.node_id).where(Breakthrough.character_id == role_id, Breakthrough.stage == stage)
    if nodes is not None:
        row = row.where(Breakthrough.node_id.in_(nodes))
    return execute(database, row.limit(1)).fetchone() is not None


def complete(database, role_id, chosen, stage):
    """Save the selected candidate only if the role has not completed this stage."""
    recorded = select(Breakthrough.stage).where(Breakthrough.character_id == role_id, Breakthrough.stage == stage)
    candidate = select(literal(role_id), literal(chosen), literal(stage)).where(~recorded.exists())
    row = insert(Breakthrough.__table__).from_select(["character_id", "node_id", "stage"], candidate)
    change_one(database, row, "Could not save Practice breakthrough")


def charge(database, role_id, node_id, stage):
    """Return unused points for the owning node and stage."""
    query = select(Charge.chance).where(
        Charge.character_id == role_id, Charge.node_id == node_id, Charge.stage == stage
    )
    row = execute(database, query).fetchone()
    return row[0] if row else 0


def save_charge(database, role_id, node_id, stage, chance):
    """Save the updated chance in the transaction spending the pills."""
    row = upsert(database, Charge.__table__).values(character_id=role_id, node_id=node_id, stage=stage, chance=chance)
    change_one(
        database,
        row.on_conflict_do_update(
            index_elements=["character_id", "node_id", "stage"], set_={"chance": row.excluded.chance}
        ),
        "Missing Practice charge",
    )


def spend_charge(database, role_id, node_id, stage):
    """Consume exactly one charged attempt before rolling the outcome."""
    removal = delete(Charge.__table__).where(
        Charge.character_id == role_id, Charge.node_id == node_id, Charge.stage == stage
    )
    change_one(database, removal, "Missing Practice attempt")
