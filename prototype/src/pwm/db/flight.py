"""Persist flights, tutorial receipts and aircraft wardrobe ownership."""

from sqlalchemy import ForeignKey, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Flight(Base):
    """Aircraft currently carrying a character."""

    __tablename__ = "global_practice_flights"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    scene_class: Mapped[int]
    aircraft_id: Mapped[int]


class TutorialClaim(Base):
    """One tutorial reward receipt per character."""

    __tablename__ = "global_flight_tutorial_claims"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)


class Appearance(Base):
    """A permanently owned aircraft appearance."""

    __tablename__ = "global_flight_wardrobe"
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    fashion_base_id: Mapped[int] = mapped_column(primary_key=True)


FLIGHT_SCHEMA = create_table(Flight)
FLIGHT_TUTORIAL_SCHEMA = create_table(TutorialClaim)
FLIGHT_WARDROBE_SCHEMA = create_table(Appearance)


def flight_state(database, role_id):
    """Return scene and aircraft for an airborne character."""
    query = select(Flight.scene_class, Flight.aircraft_id).filter_by(character_id=role_id)
    return execute(database, query).fetchone()


def takeoff(database, role_id, mode, aircraft):
    """Record a departure in the position update transaction."""
    row = insert(Flight.__table__).values(character_id=role_id, scene_class=mode, aircraft_id=aircraft)
    change_one(database, row, "Could not save practice flight")


def land(database, role_id):
    """Reject an incomplete landing or transfer."""
    row = delete(Flight.__table__).where(Flight.character_id == role_id)
    change_one(database, row, "Could not clear practice flight")


def flight_tutorial_claimed(database, role_id):
    """Check the character's tutorial receipt."""
    query = select(TutorialClaim.character_id).filter_by(character_id=role_id)
    return execute(database, query).fetchone() is not None


def claim(database, role_id):
    """Commit a receipt with its inventory grant."""
    row = insert(TutorialClaim.__table__).values(character_id=role_id)
    change_one(database, row, "Could not save the flight tutorial claim")


def owns(database, role_id, fashion_base_id):
    """Check wardrobe ownership for the selected aircraft."""
    query = select(Appearance.character_id).filter_by(character_id=role_id, fashion_base_id=fashion_base_id)
    return execute(database, query).fetchone() is not None


def register_flight_fashion(database, role_id, fashion_base_id):
    """Return whether the appearance was newly registered."""
    row = insert(Appearance.__table__).values(character_id=role_id, fashion_base_id=fashion_base_id)
    return execute(database, row.on_conflict_do_nothing()).rowcount == 1


def load_flight_fashions(database, role_id):
    """Return owned appearances in stable order."""
    query = select(Appearance.fashion_base_id).filter_by(character_id=role_id).order_by(Appearance.fashion_base_id)
    return tuple(value for (value,) in execute(database, query))
