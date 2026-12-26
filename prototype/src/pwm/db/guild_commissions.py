"""Store guild commission admissions separately from ordinary quest progress."""

from sqlalchemy import REAL, ForeignKey, Text, delete, func, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.missions import DailyAttempt
from pwm.db.query import change_one, execute, insert_key, named, upsert
from pwm.db.roles import Role, Stats


class Room(Base):
    """Persist the identity and result of one instance of a commission."""

    __tablename__ = "global_commission_rooms"

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int]
    guild_id: Mapped[int]
    party_id: Mapped[int | None] = mapped_column(index=True)
    solo_role: Mapped[int | None]
    deadline: Mapped[int]
    cleared: Mapped[bool] = mapped_column(default=False)


class Assignment(Base):
    """Bind the character's current assignment to its admission and contribution."""

    __tablename__ = "global_commission_assignments"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    accepted_day: Mapped[int]
    guild_id: Mapped[int]
    guild_membership: Mapped[str] = mapped_column(Text)
    room_id: Mapped[int | None] = mapped_column(ForeignKey(Room.id), index=True)
    party_membership: Mapped[str | None] = mapped_column(Text)
    contributed: Mapped[bool] = mapped_column(default=False)
    eligible: Mapped[bool] = mapped_column(default=False)


class BaseOrigin(Base):
    """Keep the original public position while visiting a guild's base."""

    __tablename__ = "global_commission_base_origins"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    origin: Mapped[int]
    origin_instance: Mapped[int]
    x: Mapped[float] = mapped_column(REAL)
    y: Mapped[float] = mapped_column(REAL)
    z: Mapped[float] = mapped_column(REAL)


def save_base_origin(database, role, source):
    """Remember the checked public position before entering the guild instance.

    Args:
        database: Write transaction entering the base.
        role: Character at the public origin.
        source: Public scene occupied before entry.

    Raises:
        IntegrityError: The base return point could not be stored.
    """
    values = dict(origin=source.class_id, origin_instance=source.instance, **{axis: role[axis] for axis in "xyz"})
    row = upsert(database, BaseOrigin).values(character_id=role["id"], **values)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=[BaseOrigin.character_id], set_=values),
        "Could not save guild base origin",
    )


def base_origin(database, role_id):
    """Return the public location from which this role entered its guild base.

    Args:
        database: Transaction resolving the return route.
        role_id: Guild base visitor.

    Returns:
        The saved origin or None if the role has no prior base entry.
    """
    return named(database, select(BaseOrigin.__table__).where(BaseOrigin.character_id == role_id)).fetchone()


def assignment(database, role_id, mission_id):
    """Read the identity and participation of the role's current assignment.

    Args:
        database: Transaction containing the quest state.
        role_id: Owner of the commission.
        mission_id: Assigned commission.

    Returns:
        The current assignment or None.
    """
    query = select(Assignment.__table__).where(Assignment.character_id == role_id, Assignment.mission_id == mission_id)
    return named(database, query).fetchone()


def assign(database, role_id, mission_id, day, member):
    """Store the guild membership holding this new daily assignment.

    Args:
        database: Transaction reserving ordinary quest progress.
        role_id: Character accepting a commission.
        mission_id: Assigned commission.
        day: Calendar day of acceptance.
        member: Current guild membership, including its unique enrollment ID.

    Raises:
        IntegrityError: The assignment could not be saved.
    """
    values = dict(
        accepted_day=day,
        guild_id=member["id"],
        guild_membership=member["membership_id"],
        room_id=None,
        party_membership=None,
        contributed=False,
        eligible=False,
    )
    row = upsert(database, Assignment).values(character_id=role_id, mission_id=mission_id, **values)
    change_one(
        database,
        row.on_conflict_do_update(index_elements=[Assignment.character_id, Assignment.mission_id], set_=values),
        "Could not save guild commission assignment",
    )


def discard(database, role_id, mission_id, day):
    """Discard a cancelled commission without altering its previously paid attempts.

    Args:
        database: Write transaction cancelling the objective.
        role_id: Owner of the commission.
        mission_id: Commission to cancel.
        day: Original acceptance day.

    Raises:
        IntegrityError: The valid unpaid assignment or attempt could not be deleted.
    """
    change_one(
        database,
        delete(Assignment).where(
            Assignment.character_id == role_id,
            Assignment.mission_id == mission_id,
            Assignment.accepted_day == day,
        ),
        "Could not cancel guild commission assignment",
    )
    change_one(
        database,
        delete(DailyAttempt).where(
            DailyAttempt.character_id == role_id,
            DailyAttempt.mission_id == mission_id,
            DailyAttempt.accepted_day == day,
            DailyAttempt.paid_day.is_(None),
        ),
        "Could not cancel unpaid commission attempt",
    )


def room(database, instance):
    """Read a shared room by its server-allocated instance number.

    Args:
        database: Transaction reading the room.
        instance: Allocated instance number.

    Returns:
        The shared room record or None.
    """
    return named(database, select(Room.__table__).where(Room.id == instance)).fetchone()


def open_room(database, commission_id, guild_id, role_id, party, now, duration):
    """Reuse an unfinished party instance or allocate a fresh instance.

    Args:
        database: Write transaction admitting a character.
        commission_id: Commission run by the room.
        guild_id: Guild to which all participants must belong.
        role_id: Character opening the encounter.
        party: Current party membership, if any.
        now: World clock in seconds.
        duration: Maximum active lifetime in seconds.

    Returns:
        The running room record.

    Raises:
        IntegrityError: The world has no available instance number.
    """
    party_id = party["id"] if party is not None else None
    solo_role = role_id if party_id is None else None
    query = (
        select(Room.__table__)
        .where(
            Room.mission_id == commission_id,
            Room.guild_id == guild_id,
            Room.party_id == party_id,
            Room.solo_role == solo_role,
            Room.cleared.is_(False),
            Room.deadline > now,
        )
        .order_by(Room.id.desc())
        .limit(1)
    )
    if active := named(database, query).fetchone():
        return active
    index = insert_key(
        database,
        insert(Room).values(
            mission_id=commission_id,
            guild_id=guild_id,
            party_id=party_id,
            solo_role=solo_role,
            deadline=int(now) + duration,
            cleared=False,
        ),
        "Could not open guild commission room",
    )
    if not 0 < index < 2**31:
        raise IntegrityError("No available guild commission instance number")
    return room(database, index)


def join(database, entry, run, party):
    """Bind an assignment to an encounter and reset contribution on a new run.

    Args:
        database: Write transaction admitting the role.
        entry: Accepted role assignment.
        run: Room to which the role is assigned.
        party: Current party membership or None.

    Raises:
        IntegrityError: The admission could not be stored.
    """
    party_id = None if party is None else party["membership_id"]
    change_one(
        database,
        update(Assignment)
        .where(
            Assignment.character_id == entry["character_id"],
            Assignment.mission_id == entry["mission_id"],
            Assignment.accepted_day == entry["accepted_day"],
        )
        .values(
            room_id=run["id"],
            party_membership=party_id,
            contributed=False,
            eligible=False,
        ),
        "Could not bind guild commission room",
    )


def contribute(database, entry):
    """Record that this assignment dealt validated damage on its current run.

    Args:
        database: Transaction applying the successful attack.
        entry: Current assignment of the contributing character.

    Raises:
        IntegrityError: The contribution could not be stored.
    """
    if not entry["contributed"]:
        change_one(
            database,
            update(Assignment)
            .where(
                Assignment.character_id == entry["character_id"],
                Assignment.mission_id == entry["mission_id"],
                Assignment.accepted_day == entry["accepted_day"],
                Assignment.room_id == entry["room_id"],
            )
            .values(contributed=True),
            "Could not record guild commission contribution",
        )


def mark_eligible(database, instance, role_ids):
    """Seal the individual result eligibility alongside the shared victory.

    Args:
        database: Transaction recording victory.
        instance: Exact shared room.
        role_ids: Characters whose proven contribution earns credit.
    """
    execute(
        database,
        update(Assignment)
        .where(Assignment.room_id == instance, Assignment.character_id.in_(role_ids))
        .values(eligible=True),
    )


def clear(database, instance):
    """Record one shared victory after all configured enemies have been defeated.

    Args:
        database: Write transaction applying the last defeat.
        instance: Exact room containing the defeated targets.

    Returns:
        Whether this action recorded the first victory.
    """
    change = update(Room).where(Room.id == instance, Room.cleared.is_(False)).values(cleared=True)
    return execute(database, change).rowcount == 1


def contributors(database, instance, scene_class):
    """Read living contributors whose saved position is still in the exact room.

    Args:
        database: Transaction checking the latest room occupancy.
        instance: Encounter containing the shared roster.
        scene_class: Current map of the encounter.

    Returns:
        Rows for previously contributing players who are still present and alive.
    """
    query = (
        select(Assignment.__table__)
        .join(Role, Role.character_id == Assignment.character_id)
        .join(Stats, Stats.character_id == Assignment.character_id)
        .where(
            Assignment.room_id == instance,
            Assignment.contributed.is_(True),
            Role.scene_class == scene_class,
            Role.scene_instance == instance,
            Stats.hp > 0,
        )
        .order_by(Assignment.character_id)
    )
    return named(database, query)


def paid_count(database, role_id, mission_ids, day):
    """Count eligible payouts made at or after the given day.

    Args:
        database: Transaction reading completed payouts.
        role_id: Character asking to accept an assignment.
        mission_ids: Commission IDs sharing the quota.
        day: Earliest calendar day counted, inclusive.

    Returns:
        Number of payouts consuming the limit.
    """
    query = (
        select(func.count())
        .select_from(DailyAttempt)
        .where(
            DailyAttempt.character_id == role_id,
            DailyAttempt.mission_id.in_(mission_ids),
            DailyAttempt.paid_day >= day,
        )
    )
    return execute(database, query).scalar_one()


def paid_completions(database, role_id, mission_ids):
    """Read paid assignments for objectives such as counted mentoring work.

    Args:
        database: Read transaction containing committed payouts.
        role_id: Character whose individual contributions are counted.
        mission_ids: Authored guild commission IDs eligible for the consumer.

    Returns:
        Records in chronological order with mission, accepted day and payout day.
    """
    query = (
        select(DailyAttempt.mission_id, DailyAttempt.accepted_day, DailyAttempt.paid_day)
        .where(
            DailyAttempt.character_id == role_id,
            DailyAttempt.mission_id.in_(mission_ids),
            DailyAttempt.paid_day.is_not(None),
        )
        .order_by(DailyAttempt.paid_day, DailyAttempt.mission_id)
    )
    return named(database, query).fetchall()
