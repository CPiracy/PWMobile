"""Persist Pneuma cards, star levels and the separate grade-wide shard balances."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import add_column, change_one, create_table, execute, run_ddl, table_columns, upsert
from pwm.db.roles import Role, Stats


class Card(Base):
    """One activated card and the matching dedicated shards."""

    __tablename__ = "global_pneuma"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    card_id: Mapped[int] = mapped_column(primary_key=True)
    stars: Mapped[int] = mapped_column(CheckConstraint("stars BETWEEN 1 AND 6"), server_default="1")
    shards: Mapped[int] = mapped_column(CheckConstraint("shards BETWEEN 0 AND 2147483647"))


class Universal(Base):
    """Grade-specific reserves independent of individual card balances."""

    __tablename__ = "global_pneuma_universal"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    grade: Mapped[int] = mapped_column(CheckConstraint("grade IN (2, 3)"), primary_key=True)
    shards: Mapped[int] = mapped_column(CheckConstraint("shards BETWEEN 0 AND 2147483647"))


class Deployment(Base):
    """Assign an owned card to a single position across the role's formations."""

    __tablename__ = "global_pneuma_deployments"
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "card_id"], [Card.character_id, Card.card_id], ondelete="CASCADE"),
        UniqueConstraint("character_id", "card_id"),
    )

    character_id: Mapped[int] = mapped_column(primary_key=True)
    formation: Mapped[int] = mapped_column(CheckConstraint("formation BETWEEN 0 AND 9"), primary_key=True)
    slot: Mapped[int] = mapped_column(CheckConstraint("slot BETWEEN 0 AND 4"), primary_key=True)
    card_id: Mapped[int]


class HealthBonus(Base):
    """The Pneuma portion already included in the role's saved maximum health."""

    __tablename__ = "global_pneuma_health"

    character_id: Mapped[int] = mapped_column(ForeignKey(Stats.character_id, ondelete="CASCADE"), primary_key=True)
    amount: Mapped[int] = mapped_column(CheckConstraint("amount BETWEEN 1 AND 2147483646"))


SCHEMA = create_table(Card)
UNIVERSAL_SCHEMA = create_table(Universal)
DEPLOYMENT_SCHEMA = create_table(Deployment)
HEALTH_SCHEMA = create_table(HealthBonus)


def create_schema(database):
    """Retain the original one-star state when upgrading existing collections."""
    run_ddl(database, SCHEMA)
    if "stars" not in table_columns(database, Card.__tablename__):
        add_column(database, Card.stars)
    run_ddl(database, UNIVERSAL_SCHEMA)


def create_formation_schema(database):
    """Add formation positions and inherited resource adjustments to an existing collection."""
    run_ddl(database, DEPLOYMENT_SCHEMA)
    run_ddl(database, HEALTH_SCHEMA)


def health_roles(database, *, include_deployments):
    """Find roles whose resource limits may change when the formation profile is mounted.

    Args:
        database: Startup transaction that can read role and deployment records.
        include_deployments: Include positions that may gain health under the new profile.

    Returns:
        Role snapshots containing ID, level, current health and the saved health limit.
    """
    ids = select(HealthBonus.character_id)
    if include_deployments:
        ids = ids.union(select(Deployment.character_id))
    roles = select(Stats.character_id.label("id"), Stats.level, Stats.hp, Stats.max_hp)
    return execute(database, roles.where(Stats.character_id.in_(ids))).mappings()


def health_bonus(database, role_id):
    """Read the amount already applied to the saved health limit."""
    row = execute(database, select(HealthBonus.amount).where(HealthBonus.character_id == role_id)).fetchone()
    return row[0] if row is not None else 0


def save_health_bonus(database, role_id, amount):
    """Record the applied amount in the same transaction as the character stats.

    Args:
        database: Transaction that updates the role's maximum health.
        role_id: Character whose health changed.
        amount: Applied bonus, or zero to clear the previously applied bonus.

    Raises:
        sqlite3.IntegrityError: The requested marker change did not affect the saved row.
    """
    if amount:
        row = upsert(database, HealthBonus).values(character_id=role_id, amount=amount)
        statement = row.on_conflict_do_update(
            index_elements=[HealthBonus.character_id], set_={"amount": row.excluded.amount}
        )
    else:
        statement = delete(HealthBonus).where(HealthBonus.character_id == role_id)
    change_one(database, statement, "Could not save Pneuma maximum health contribution")


def deployments(database, role_id):
    """Read the selected role's equipped cards and their current stars.

    Args:
        database: Transaction holding positions and collection ranks.
        role_id: Character who owns the assignments.

    Returns:
        Rows of formation, slot, card ID and rank, ordered by position.
    """
    statement = (
        select(Deployment.formation, Deployment.slot, Deployment.card_id, Card.stars)
        .join(Card)
        .where(Deployment.character_id == role_id)
        .order_by(Deployment.formation, Deployment.slot)
    )
    return execute(database, statement)


def save_deployment(database, role_id, formation, slot, card_id):
    """Replace or clear a position without updating the card collection.

    Args:
        database: Transaction that validated the ownership of the assignment.
        role_id: Character owning the selected position.
        formation: Formation index.
        slot: Position within the formation.
        card_id: Owned card to assign, or None to clear the existing assignment.

    Raises:
        sqlite3.IntegrityError: The requested write did not affect the position.
    """
    if card_id is None:
        statement = delete(Deployment).where(
            Deployment.character_id == role_id, Deployment.formation == formation, Deployment.slot == slot
        )
    else:
        row = upsert(database, Deployment).values(character_id=role_id, formation=formation, slot=slot, card_id=card_id)
        statement = row.on_conflict_do_update(
            index_elements=[Deployment.character_id, Deployment.formation, Deployment.slot],
            set_={"card_id": row.excluded.card_id},
        )
    change_one(database, statement, "Could not save Pneuma deployment")


def cards(database, role_id):
    """Read the collection in stable template order for synchronization."""
    query = select(Card.card_id, Card.shards, Card.stars).where(Card.character_id == role_id).order_by(Card.card_id)
    return execute(database, query)


def highest_stars(database, card_ids):
    """Return the highest saved rank of each selected card across this world's roles.

    Args:
        database: World transaction holding the active card collection.
        card_ids: Card template IDs configured by the formation profile.

    Returns:
        The subset of selected card IDs with a saved rank, mapped to that rank.
    """
    query = select(Card.card_id, func.max(Card.stars)).where(Card.card_id.in_(card_ids)).group_by(Card.card_id)
    return dict(execute(database, query).fetchall())


def card(database, role_id, card_id, *, minimum_level=None):
    """Find a card and optionally enforce the persisted owner level before an upgrade."""
    query = select(Card.shards, Card.stars).where(Card.character_id == role_id, Card.card_id == card_id)
    if minimum_level is not None:
        query = query.join(Stats, Card.character_id == Stats.character_id).where(Stats.level >= minimum_level)
    return execute(database, query).fetchone()


def star_up(database, role_id, card_id, stars, cost):
    """Only debit the matching card if the checked star level and balance are still valid."""
    statement = (
        update(Card.__table__)
        .where(Card.character_id == role_id, Card.card_id == card_id, Card.stars == stars, Card.shards >= cost)
        .values(stars=Card.stars + 1, shards=Card.shards - cost)
    )
    return execute(database, statement).rowcount == 1


def activate(database, role_id, card_id):
    """Require the initial card to be stored before its scroll is spent."""
    row = insert(Card.__table__).values(character_id=role_id, card_id=card_id, shards=0)
    change_one(database, row, "Could not activate Pneuma card")


def save_shards(database, role_id, card_id, shards):
    """Store the updated balance in the active item transaction."""
    row = update(Card.__table__).where(Card.character_id == role_id, Card.card_id == card_id).values(shards=shards)
    change_one(database, row, "Could not save Pneuma card shards")


def universal(database, role_id):
    """Read the owned balances by grade."""
    query = select(Universal.grade, Universal.shards).where(Universal.character_id == role_id)
    return dict(execute(database, query).fetchall())


def deposit(database, role_id, grade, count):
    """Require a durable credit to the selected grade or roll back the consumed material."""
    row = upsert(database, Universal.__table__).values(character_id=role_id, grade=grade, shards=count)
    statement = row.on_conflict_do_update(
        index_elements=[Universal.character_id, Universal.grade],
        set_={"shards": Universal.shards + row.excluded.shards},
    )
    change_one(database, statement, "Could not save universal Pneuma shards")
