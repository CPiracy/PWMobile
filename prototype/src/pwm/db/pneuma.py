"""Persist Pneuma cards, star levels and the separate grade-wide shard balances."""

from sqlalchemy import CheckConstraint, ForeignKey, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns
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


SCHEMA = create_table(Card)
UNIVERSAL_SCHEMA = create_table(Universal)


def create_schema(database):
    """Retain the original one-star state when upgrading existing collections."""
    run_ddl(database, SCHEMA)
    if "stars" not in table_columns(database, Card.__tablename__):
        run_ddl(
            database,
            "ALTER TABLE global_pneuma ADD COLUMN stars INTEGER NOT NULL DEFAULT 1 CHECK (stars BETWEEN 1 AND 6)",
        )
    run_ddl(database, UNIVERSAL_SCHEMA)


def cards(database, role_id):
    """Read the collection in stable template order for synchronization."""
    query = select(Card.card_id, Card.shards, Card.stars).where(Card.character_id == role_id).order_by(Card.card_id)
    return execute(database, query)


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
    row = insert(Universal.__table__).values(character_id=role_id, grade=grade, shards=count)
    statement = row.on_conflict_do_update(
        index_elements=[Universal.character_id, Universal.grade],
        set_={"shards": Universal.shards + row.excluded.shards},
    )
    change_one(database, statement, "Could not save universal Pneuma shards")
