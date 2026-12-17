"""Persist daily gift progress and one-time tournament rewards."""

from sqlalchemy import ForeignKey, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class GiftProgress(Base):
    """Count complete bundles only."""

    __tablename__ = "global_new_server_gifts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    claimed: Mapped[int]
    last_day: Mapped[int]


class TournamentClaim(Base):
    """One permanent pearl receipt for the character that received it."""

    __tablename__ = "global_tournament_lottery"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    stone_id: Mapped[int]


SCHEMA = create_table(GiftProgress)
TOURNAMENT_SCHEMA = create_table(TournamentClaim)


def claimed_pearl(database, role_id):
    """Check the same receipt for both the dialogue option and its reward."""
    query = select(TournamentClaim.character_id).where(TournamentClaim.character_id == role_id)
    return execute(database, query).fetchone() is not None


def claim_pearl(database, role_id, stone_id):
    """Require a receipt in the same transaction that adds the pearl to the bag."""
    statement = insert(TournamentClaim.__table__).values(character_id=role_id, stone_id=stone_id)
    change_one(database, statement, "Tournament pearl receipt was not saved")


def progress(database, role_id):
    """Find the count and last day on which a complete gift was granted."""
    query = select(GiftProgress.claimed, GiftProgress.last_day).where(GiftProgress.character_id == role_id)
    return execute(database, query).fetchone()


def mark_claimed(database, role_id, count, day):
    """Advance the count only after every item and currency update succeeded."""
    row = insert(GiftProgress).values(character_id=role_id, claimed=count, last_day=day)
    query = row.on_conflict_do_update(
        index_elements=[GiftProgress.character_id],
        set_={"claimed": row.excluded.claimed, "last_day": row.excluded.last_day},
        where=(GiftProgress.claimed == count - 1) & (GiftProgress.last_day < day),
    )
    change_one(database, query, "Could not save new server gift progress")
