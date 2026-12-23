"""Manage account-scoped Global roles, saved positions and progression."""

from sqlalchemy import (
    REAL,
    CheckConstraint,
    ForeignKey,
    LargeBinary,
    Text,
    case,
    cast,
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.errors import OperationalError
from pwm.db.query import change_one, create_table, execute, named
from pwm.db.transaction import transaction


class Role(Base):
    """Character appearance and last saved location in the world."""

    __tablename__ = "global_roles"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    sex: Mapped[int]
    profession: Mapped[int]
    hair: Mapped[int]
    face: Mapped[int]
    body: Mapped[int]
    x: Mapped[float] = mapped_column(REAL)
    y: Mapped[float] = mapped_column(REAL)
    z: Mapped[float] = mapped_column(REAL)
    appearance: Mapped[bytes] = mapped_column(server_default=cast(literal(""), LargeBinary))
    ground_profile: Mapped[str | None] = mapped_column(Text)
    scene_class: Mapped[int | None]
    scene_instance: Mapped[int | None]
    public_line: Mapped[bool | None]
    skill_soul: Mapped[int | None] = mapped_column(CheckConstraint("skill_soul BETWEEN 0 AND 2147483647"))
    divinity: Mapped[int | None] = mapped_column(CheckConstraint("divinity >= 0"))


class Stats(Base):
    """Optional progression record for an initialized game character."""

    __tablename__ = "global_role_stats"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    level: Mapped[int] = mapped_column(CheckConstraint("level BETWEEN 1 AND 2147483647"))
    hp: Mapped[int] = mapped_column(CheckConstraint("hp BETWEEN 0 AND max_hp"))
    max_hp: Mapped[int] = mapped_column(CheckConstraint("max_hp BETWEEN 1 AND 2147483647"))
    mp: Mapped[int] = mapped_column(CheckConstraint("mp BETWEEN 0 AND max_mp"))
    max_mp: Mapped[int] = mapped_column(CheckConstraint("max_mp BETWEEN 0 AND 2147483647"))
    experience: Mapped[int] = mapped_column(CheckConstraint("experience >= 0"))
    strength: Mapped[int] = mapped_column(CheckConstraint("strength BETWEEN 0 AND 2147483647"))
    dexterity: Mapped[int] = mapped_column(CheckConstraint("dexterity BETWEEN 0 AND 2147483647"))
    vitality: Mapped[int] = mapped_column(CheckConstraint("vitality BETWEEN 0 AND 2147483647"))
    magic: Mapped[int] = mapped_column(CheckConstraint("magic BETWEEN 0 AND 2147483647"))
    luck: Mapped[int | None] = mapped_column(CheckConstraint("luck BETWEEN -2147483648 AND 2147483647"))


ROLE_SCHEMA = create_table(Role)
STATS_SCHEMA = create_table(Stats)


_ROLES = (
    select(
        Character.id,
        Character.name,
        *[column for column in Role.__table__.columns if column.name not in {"character_id", "public_line"}],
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
    with transaction(engine) as session:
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
    with transaction(engine) as session:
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
        pwm.db.errors.OperationalError: The insert was ignored by the database.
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
        raise OperationalError("Could not save the game role")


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


def initialize_stats(database, profession, sex, stats, role_id=None):
    """Populate only missing progression rows without overwriting a returning player."""
    characters = select(
        Role.character_id,
        literal(1),
        literal(stats["hp"]),
        literal(stats["max_hp"]),
        literal(stats["max_mp"]),
        literal(stats["max_mp"]),
        literal(0),
        *(literal(stats[stat]) for stat in ("strength", "dexterity", "vitality", "magic")),
    ).where(Role.profession == profession, Role.sex == sex)
    if role_id is not None:
        characters = characters.where(Role.character_id == role_id)
    missing = characters.where(Role.character_id.not_in(select(Stats.character_id)))
    statement = insert(Stats.__table__).from_select(
        (
            "character_id",
            "level",
            "hp",
            "max_hp",
            "mp",
            "max_mp",
            "experience",
            "strength",
            "dexterity",
            "vitality",
            "magic",
        ),
        missing,
    )
    inserted = execute(database, statement)
    if role_id is None or inserted.rowcount != 1:
        pending = missing.with_only_columns(Role.character_id).limit(1)
        if execute(database, pending).fetchone() is not None:
            raise OperationalError("Could not initialize role stats")


def levels(database, role_ids):
    """Read the recorded levels for a group of entering players."""
    query = select(Stats.character_id, Stats.level).where(Stats.character_id.in_(role_ids))
    return dict(execute(database, query).fetchall())


def level(database, role_id):
    """Return no level for a role without a progression record."""
    row = execute(database, select(Stats.level).where(Stats.character_id == role_id)).fetchone()
    return row[0] if row is not None else None


def mission_access_role(database, role_id):
    """Read the current stored level and profession in the admission transaction."""
    query = (
        select(Role.profession, func.coalesce(Stats.level, 1))
        .outerjoin(Stats, Stats.character_id == Role.character_id)
        .where(Role.character_id == role_id)
    )
    row = execute(database, query).fetchone()
    return {"profession": row[0], "level": row[1]} if row is not None else None


def participants(database, role_ids):
    """Read the public identity fields used on the match scoreboard."""
    query = (
        select(Character.id, Character.name, Role.sex, Role.profession)
        .join(Role, Role.character_id == Character.id)
        .where(Character.id.in_(role_ids))
    )
    return {row["id"]: row for row in named(database, query)}


def in_scene(database, role_id, scene_class):
    """Check that the saved location still matches the expected lobby."""
    query = select(Role.character_id).where(Role.character_id == role_id, Role.scene_class == scene_class)
    return execute(database, query).fetchone() is not None


def update_role_position(database, account_id, role_id, position, scene, ground_profile):
    """Move a role only if the account still owns it in the current transaction."""
    owner = select(Character.id).where(Character.id == role_id, Character.account_id == account_id).exists()
    x, y, z = position
    statement = (
        update(Role.__table__)
        .where(Role.character_id == role_id, owner)
        .values(
            x=x,
            y=y,
            z=z,
            ground_profile=ground_profile,
            scene_class=scene.class_id,
            scene_instance=scene.instance,
            public_line=True if scene.extra_lines else None,
        )
    )
    return execute(database, statement).rowcount


def has_public_line(database, role_id):
    """Check whether the saved position was assigned by a public line profile.

    Args:
        database: Transaction holding the saved character.
        role_id: Character whose position is being restored.

    Returns:
        True if the saved position came from an enabled line profile.
    """
    return bool(execute(database, select(Role.public_line).where(Role.character_id == role_id)).scalar())


def save_stats(database, role_id, **attributes):
    """Require the progression change to commit with any associated costs or rewards."""
    statement = update(Stats.__table__).where(Stats.character_id == role_id).values(**attributes)
    change_one(database, statement, "Could not save role stats")


def save_role_progression(database, role):
    """Apply a level change while preserving any separately earned luck."""
    fields = ("level", "experience", "hp", "mp", "max_hp", "max_mp", "strength", "dexterity", "vitality", "magic")
    save_stats(database, role["id"], **{field: role[field] for field in fields})


def revive(database, role_id):
    """Recover a defeated role once, rejecting a second charge after recovery."""
    statement = (
        update(Stats.__table__)
        .where(Stats.character_id == role_id, Stats.hp == 0)
        .values(hp=Stats.max_hp, mp=Stats.max_mp)
    )
    change_one(database, statement, "Could not save practice recovery resources")


def save_pill_balance(database, role_id, resource, amount):
    """Require a durable balance update within the item or skill transaction."""
    column = {"skill_soul": Role.skill_soul, "divinity": Role.divinity}[resource]
    statement = update(Role.__table__).where(Role.character_id == role_id).values({column: amount})
    change_one(database, statement, "Could not save pill balance")


def adjust_max_hp(database, role_id, delta, error):
    """Apply a bounded health change and clamp current HP without healing the character."""
    maximum = Stats.max_hp + delta
    statement = (
        update(Stats.__table__)
        .where(Stats.character_id == role_id, maximum.between(1, 2147483647))
        .values(max_hp=maximum, hp=case((Stats.hp > maximum, maximum), else_=Stats.hp))
    )
    change_one(database, statement, error)
