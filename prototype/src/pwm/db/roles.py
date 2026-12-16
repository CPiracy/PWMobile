"""Read the Global role selection screen from one account-scoped statement."""

import sqlite3

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import execute


class Role(Base):
    """Character appearance and last saved location in the world."""

    __tablename__ = "global_roles"

    character_id: Mapped[int] = mapped_column(primary_key=True)
    sex: Mapped[int]
    profession: Mapped[int]
    hair: Mapped[int]
    face: Mapped[int]
    body: Mapped[int]
    x: Mapped[float]
    y: Mapped[float]
    z: Mapped[float]
    appearance: Mapped[bytes]
    ground_profile: Mapped[str | None]
    scene_class: Mapped[int | None]
    scene_instance: Mapped[int | None]
    skill_soul: Mapped[int | None]
    divinity: Mapped[int | None]


class Stats(Base):
    """Optional progression record for an initialized game character."""

    __tablename__ = "global_role_stats"

    character_id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[int]
    hp: Mapped[int]
    max_hp: Mapped[int]
    mp: Mapped[int]
    max_mp: Mapped[int]
    experience: Mapped[int]
    strength: Mapped[int]
    dexterity: Mapped[int]
    vitality: Mapped[int]
    magic: Mapped[int]
    luck: Mapped[int | None]


_ROLES = (
    select(
        Character.id,
        Character.name,
        *[column for column in Role.__table__.columns if column.name != "character_id"],
        func.coalesce(Stats.level, 1).label("level"),
        *[column for column in Stats.__table__.columns if column.name not in {"character_id", "level"}],
    )
    .select_from(Character)
    .join(Role, Role.character_id == Character.id)
    .outerjoin(Stats, Stats.character_id == Character.id)
)


def list_roles(engine, account_id):
    """Return all selectable roles for this account in stable creation order."""
    query = _ROLES.where(Character.account_id == account_id).order_by(Character.id)
    with Session(engine) as session:
        return [dict(row) for row in session.execute(query).mappings()]


def owned_role(database, account_id, role_id):
    """Read the selected role from its owner's current transaction.

    Args:
        database: Active session of the operation reading or updating the role.
        account_id: Expected owner of the saved role.
        role_id: Selected character identifier.

    Returns:
        A detached snapshot or None if this account cannot select the role.
    """
    query = _ROLES.where(Character.account_id == account_id, Character.id == role_id)
    row = database.execute(query).mappings().one_or_none()
    return dict(row) if row is not None else None


def get_role(engine, account_id, role_id):
    """Return a saved role or None if absent or owned by another account."""
    with Session(engine) as session:
        return owned_role(session, account_id, role_id)


def insert_role(database, role_id, attributes, appearance, position, ground_profile, scene_class):
    """Insert the initial playable character in the name reservation transaction.

    Args:
        database: Active session that already reserved the name.
        role_id: Identifier allocated by the account store.
        attributes: Validated sex, profession, hair, face and body values.
        appearance: Encoded appearance parameters.
        position: Initial world coordinates.
        ground_profile: Optional height profile for this location.
        scene_class: Starting scene identifier.

    Raises:
        sqlite3.OperationalError: The insert was ignored by the database.
    """
    sex, profession, hair, face, body = attributes
    x, y, z = position
    saved = database.execute(
        insert(Role).values(
            character_id=role_id,
            sex=sex,
            profession=profession,
            hair=hair,
            face=face,
            body=body,
            x=x,
            y=y,
            z=z,
            appearance=appearance,
            ground_profile=ground_profile,
            scene_class=scene_class,
        )
    )
    if saved.rowcount != 1:
        raise sqlite3.OperationalError("Could not save the game role")


def character_name(database, role_id):
    """Read the public character name in the caller's snapshot."""
    row = execute(database, select(Character.name).where(Character.id == role_id)).fetchone()
    return row[0] if row is not None else None


def role_exists(database, role_id):
    """Check that the referenced character has entered the game."""
    return execute(database, select(Role.character_id).where(Role.character_id == role_id)).fetchone() is not None


def account_for_role(database, role_id):
    """Return the account that should receive an update after the transaction commits."""
    row = execute(database, select(Character.account_id).where(Character.id == role_id)).fetchone()
    return row[0] if row is not None else None


def owns_role(database, account_id, role_id):
    """Check that the requested role belongs to the account and has game state."""
    query = (
        select(Character.id)
        .join(Role, Role.character_id == Character.id)
        .where(Character.id == role_id, Character.account_id == account_id)
    )
    return execute(database, query).fetchone() is not None
