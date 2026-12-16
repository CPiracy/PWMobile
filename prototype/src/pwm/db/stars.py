"""Persist Starplate feeds, selected traits and Constellation slots."""

from sqlalchemy import CheckConstraint, ForeignKey, case, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.equipment import Equipment
from pwm.db.query import change_one, create_table, execute, run_ddl, table_columns
from pwm.db.roles import Role


class Trait(Base):
    """Selected Starplate trait for a character."""

    __tablename__ = "global_starplate_traits"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    star_id: Mapped[int] = mapped_column(CheckConstraint("star_id > 0"))


class Experience(Base):
    """Star points and the level earned by the player."""

    __tablename__ = "global_starplate_experience"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    star_id: Mapped[int] = mapped_column(CheckConstraint("star_id > 0"), primary_key=True)
    experience: Mapped[int] = mapped_column(CheckConstraint("experience > 0"))
    level: Mapped[int | None] = mapped_column(CheckConstraint("level BETWEEN 1 AND 2147483647"))


class Stargaze(Base):
    """Permanent level independent from the current trait."""

    __tablename__ = "global_starplate_stargaze_levels"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    star_id: Mapped[int] = mapped_column(CheckConstraint("star_id > 0"), primary_key=True)
    level: Mapped[int] = mapped_column(CheckConstraint("level BETWEEN 1 AND 2147483647"))


class Quota(Base):
    """Count feed actions only within the stored world week."""

    __tablename__ = "global_starplate_weekly_feeds"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    week_start: Mapped[int]
    used: Mapped[int] = mapped_column(CheckConstraint("used > 0"))


class SlotKey:
    """Identify a slot by owner, planet and location on that planet."""

    character_id: Mapped[int] = mapped_column(
        ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True, sort_order=-3
    )
    planet_id: Mapped[int] = mapped_column(primary_key=True, sort_order=-2)
    slot_id: Mapped[int] = mapped_column(primary_key=True, sort_order=-1)


class Slot(SlotKey, Base):
    """Persistent rank for the selected planet and slot."""

    __tablename__ = "global_constellation_slots"

    rank: Mapped[int] = mapped_column(CheckConstraint("rank > 0"), server_default="1")


class Shift(SlotKey, Base):
    """Accepted shift properties, excluding unconfirmed previews."""

    __tablename__ = "global_constellation_shifts"

    element_id: Mapped[int]
    element_value: Mapped[int]
    base_id: Mapped[int]
    base_value: Mapped[int]


STARPLATE_SCHEMA = create_table(Trait)
STARPLATE_EXPERIENCE_SCHEMA = create_table(Experience)
STARPLATE_STARGAZE_SCHEMA = create_table(Stargaze)
STARPLATE_WEEKLY_FEED_SCHEMA = create_table(Quota)
SLOT_SCHEMA = create_table(Slot)
STAR_SHIFT_SCHEMA = create_table(Shift)


def create_experience_schema(database):
    """Allow previous experience rows to inherit authored starting levels."""
    run_ddl(database, STARPLATE_EXPERIENCE_SCHEMA)
    if "level" not in table_columns(database, Experience.__tablename__):
        run_ddl(
            database,
            "ALTER TABLE global_starplate_experience ADD COLUMN level INTEGER CHECK (level BETWEEN 1 AND 2147483647)",
        )


def initialize_slots(database):
    """Adopt legacy occupied constellation slots as rank one."""
    run_ddl(database, SLOT_SCHEMA)
    if "rank" not in table_columns(database, Slot.__tablename__):
        run_ddl(
            database,
            "ALTER TABLE global_constellation_slots ADD COLUMN rank INTEGER NOT NULL DEFAULT 1 CHECK (rank > 0)",
        )


def equipped(database, role_id, slot, item_id):
    """Require the actual item in the active equipment slot."""
    query = select(Equipment.character_id).where(
        Equipment.character_id == role_id, Equipment.slot == slot, Equipment.item_id == item_id
    )
    return execute(database, query).fetchone() is not None


def selected(database, role_id):
    """Return zero when the player has not selected a trait."""
    row = execute(database, select(Trait.star_id).where(Trait.character_id == role_id)).fetchone()
    return row[0] if row is not None else 0


def select_trait(database, role_id, star):
    """Set one selected star, or clear the active trait for zero."""
    if star:
        row = insert(Trait).values(character_id=role_id, star_id=star)
        statement = row.on_conflict_do_update(index_elements=[Trait.character_id], set_={"star_id": star})
    else:
        statement = delete(Trait).where(Trait.character_id == role_id)
    return star if execute(database, statement).rowcount == 1 else None


def experience(database, role_id, star):
    """Read the recorded points and optional earned level for one star."""
    query = select(Experience.experience, Experience.level).where(
        Experience.character_id == role_id, Experience.star_id == star
    )
    return execute(database, query).fetchone()


def progress(database, role_id):
    """Read all recorded stars for the current snapshot."""
    query = select(Experience.star_id, Experience.experience, Experience.level).where(
        Experience.character_id == role_id
    )
    return {star: (points, level) for star, points, level in execute(database, query)}


def balance_level(database, role_id, star):
    """Read the level of a stargazing upgrade or None for the profile default."""
    query = select(Stargaze.level).where(Stargaze.character_id == role_id, Stargaze.star_id == star)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def save_balance(database, role_id, star, level):
    """Fail the inventory transaction if the level cannot be recorded."""
    query = insert(Stargaze).values(character_id=role_id, star_id=star, level=level)
    change_one(database, query, "Could not save Starplate Balance rank")


def save_feed(database, role_id, star, points, level, *, week_start):
    """Save experience and consume an optional weekly allowance with the material debit."""
    row = insert(Experience).values(character_id=role_id, star_id=star, experience=points, level=level)
    change_one(
        database,
        row.on_conflict_do_update(
            index_elements=[Experience.character_id, Experience.star_id], set_={"experience": points, "level": level}
        ),
        "Could not save Starplate experience",
    )
    if week_start is not None:
        count = insert(Quota).values(character_id=role_id, week_start=week_start, used=1)
        statement = count.on_conflict_do_update(
            index_elements=[Quota.character_id],
            set_={"week_start": week_start, "used": case((Quota.week_start == week_start, Quota.used + 1), else_=1)},
        )
        change_one(database, statement, "Could not save Starplate weekly feed quota")


def feed_count(database, role_id, week_start):
    """Read a count for the selected world week only."""
    row = execute(
        database, select(Quota.used).where(Quota.character_id == role_id, Quota.week_start == week_start)
    ).fetchone()
    return row[0] if row is not None else 0


def slot_ranks(database, role_id, planet):
    """Return the rank by position for active constellation slots."""
    query = select(Slot.slot_id, Slot.rank).where(Slot.character_id == role_id, Slot.planet_id == planet)
    return dict(execute(database, query).fetchall())


def save_slot(database, role_id, planet, slot, rank):
    """Persist the purchased rank inside the cost transaction."""
    row = insert(Slot).values(character_id=role_id, planet_id=planet, slot_id=slot, rank=rank)
    statement = row.on_conflict_do_update(
        index_elements=[Slot.character_id, Slot.planet_id, Slot.slot_id], set_={"rank": rank}
    )
    change_one(database, statement, "Could not save the validated Constellation upgrade")


def shift(database, role_id, planet, slot):
    """Return confirmed elements and base attributes for one slot."""
    query = select(Shift.element_id, Shift.element_value, Shift.base_id, Shift.base_value)
    return execute(
        database, query.where(Shift.character_id == role_id, Shift.planet_id == planet, Shift.slot_id == slot)
    ).fetchone()


def save_shift(database, role_id, planet, slot, properties):
    """Commit a confirmed shift together with its optional material cost."""
    row = insert(Shift).values(character_id=role_id, planet_id=planet, slot_id=slot, **properties)
    statement = row.on_conflict_do_update(
        index_elements=[Shift.character_id, Shift.planet_id, Shift.slot_id], set_=properties
    )
    change_one(database, statement, "Could not save the checked Star Shift replacement")
