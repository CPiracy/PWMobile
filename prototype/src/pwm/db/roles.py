"""Read the Global role selection screen from one account-scoped statement."""

from sqlalchemy import func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from pwm.db.accounts import Base, Character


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
