"""Persist AirBus checkpoints and verified terminal arrivals."""

from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import CheckConstraint, ForeignKey, delete, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import change_one, execute, upsert
from pwm.db.roles import Role
from pwm.db.schema import ensure_tables, migration


class ActiveRide(Base):
    """One active itinerary and its most recently committed leg."""

    __tablename__ = "global_airbus_rides"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    attempt: Mapped[str]
    route: Mapped[str]
    departed_at_ms: Mapped[int]
    leg: Mapped[int] = mapped_column(CheckConstraint("leg >= 0"))


class CompletedRide(Base):
    """A durable receipt for reaching a line's terminal scene."""

    __tablename__ = "global_airbus_arrivals"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    line_id: Mapped[int] = mapped_column(primary_key=True)
    scene_class: Mapped[int] = mapped_column(primary_key=True)


@dataclass(frozen=True)
class RideCheckpoint:
    """Values required to reconstruct a validated server itinerary."""

    attempt: str
    route: str
    departed_at_ms: int
    leg: int


def ensure_schema(database):
    """Install the optional travel tables in the startup transaction.

    Args:
        database: World schema transaction with the role table installed.
    """
    with migration(database):
        ensure_tables(database, ActiveRide, CompletedRide)


def current(database, role_id):
    """Read the character's committed travel checkpoint.

    Args:
        database: Current world transaction.
        role_id: Owner of the itinerary.

    Returns:
        The stored route checkpoint, or None without a pending ride.
    """
    query = select(ActiveRide.attempt, ActiveRide.route, ActiveRide.departed_at_ms, ActiveRide.leg).where(
        ActiveRide.character_id == role_id
    )
    row = execute(database, query).one_or_none()
    return RideCheckpoint(*row) if row is not None else None


def begin(database, role_id, route, departed_at_ms):
    """Reserve one trip before acknowledging boarding.

    Args:
        database: Write transaction that verified the role and boarding gate.
        role_id: Character starting the ride.
        route: Identity of the validated itinerary.
        departed_at_ms: Server time used for checkpoint deadlines.

    Returns:
        The trip identity, or None if the role already has a pending ride.
    """
    attempt = uuid4().hex
    statement = (
        upsert(database, ActiveRide)
        .values(character_id=role_id, attempt=attempt, route=route, departed_at_ms=departed_at_ms, leg=0)
        .on_conflict_do_nothing(index_elements=[ActiveRide.character_id])
    )
    return attempt if execute(database, statement).rowcount == 1 else None


def advance(database, role_id, attempt, leg):
    """Commit the next leg alongside the character's new scene position.

    Args:
        database: Current write transaction saving the destination.
        role_id: Character taking the authorized boundary.
        attempt: Identity of the active ride.
        leg: Next leg, immediately following the stored checkpoint.

    Raises:
        pwm.db.errors.IntegrityError: The expected ride or prior leg has changed.
    """
    statement = (
        update(ActiveRide)
        .where(ActiveRide.character_id == role_id, ActiveRide.attempt == attempt, ActiveRide.leg == leg - 1)
        .values(leg=leg)
    )
    change_one(database, statement, "Could not advance the AirBus checkpoint")


def discard(database, role_id, attempt, leg):
    """Remove exactly the expected checkpoint owned by this character.

    Args:
        database: Current write transaction.
        role_id: Character whose checkpoint is being removed.
        attempt: Identity of the ride being discarded.
        leg: Expected committed leg.

    Returns:
        Whether the current checkpoint was removed.
    """
    statement = delete(ActiveRide).where(
        ActiveRide.character_id == role_id, ActiveRide.attempt == attempt, ActiveRide.leg == leg
    )
    return execute(database, statement).rowcount == 1


def complete(database, role_id, line_id, scene_class):
    """Remember an authorized terminal arrival without duplicating its receipt.

    Args:
        database: Write transaction landing the role and consuming the ride.
        role_id: Character that completed the route.
        line_id: Line taken by the character.
        scene_class: Terminal public scene of the route.

    Raises:
        pwm.db.errors.IntegrityError: The arrival receipt could not be saved.
    """
    statement = (
        upsert(database, CompletedRide)
        .values(character_id=role_id, line_id=line_id, scene_class=scene_class)
        .on_conflict_do_nothing(
            index_elements=[CompletedRide.character_id, CompletedRide.line_id, CompletedRide.scene_class]
        )
    )
    if execute(database, statement).rowcount != 1 and not arrived(database, role_id, line_id, scene_class):
        raise IntegrityError("Could not save the AirBus arrival")


def arrived(database, role_id, line_id, scene_class):
    """Check whether the role has completed the indicated line at this destination.

    Args:
        database: Transaction containing current travel and mission state.
        role_id: Character whose arrival must have been recorded.
        line_id: Required line identifier.
        scene_class: Required terminal scene.

    Returns:
        Whether a verified terminal arrival exists for this role.
    """
    query = select(CompletedRide.character_id).where(
        CompletedRide.character_id == role_id,
        CompletedRide.line_id == line_id,
        CompletedRide.scene_class == scene_class,
    )
    return execute(database, query).scalar() is not None
