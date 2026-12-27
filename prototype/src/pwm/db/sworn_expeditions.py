"""Persist enrolled participants and completed missions from sworn expeditions."""

from sqlalchemy import ForeignKey, String, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import execute
from pwm.db.roles import Role, Stats


class Expedition(Base):
    """A specific run bound to one roster and native mission route."""

    __tablename__ = "global_sworn_expeditions"
    id: Mapped[int] = mapped_column(primary_key=True)
    circle_id: Mapped[int] = mapped_column(ForeignKey("global_sworn_circles.id"))
    leader: Mapped[int] = mapped_column(ForeignKey(Character.id))
    party_id: Mapped[int]
    mission_id: Mapped[int]
    scene_class: Mapped[int]
    started_at: Mapped[int]
    deadline: Mapped[int]
    result: Mapped[str | None] = mapped_column(String(12))


class Participant(Base):
    """Attendance and damage belong to an exact round and party enrollment."""

    __tablename__ = "global_sworn_expedition_members"
    expedition_id: Mapped[int] = mapped_column(ForeignKey(Expedition.id), primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    enrollment: Mapped[str] = mapped_column(String(64))
    contributed: Mapped[bool] = mapped_column(default=False)
    qualified: Mapped[bool] = mapped_column(default=False)


def expedition(database, instance):
    """Read the persisted room assignment by its server-issued instance."""
    return (
        execute(database, select(*Expedition.__table__.columns).where(Expedition.id == instance))
        .mappings()
        .one_or_none()
    )


def current(database, circle_id, mission_id, now):
    """Find a still open run for this exact circle and objective."""
    query = select(Expedition.id).where(
        Expedition.circle_id == circle_id,
        Expedition.mission_id == mission_id,
        Expedition.result.is_(None),
        Expedition.deadline > now,
    )
    return execute(database, query).scalar_one_or_none()


def member(database, instance, role_id):
    """Read the fixed enrollment of a character in this round."""
    query = select(*Participant.__table__.columns).where(
        Participant.expedition_id == instance,
        Participant.character_id == role_id,
    )
    return execute(database, query).mappings().one_or_none()


def contributors(database, instance):
    """Yield the exact confirmed member enrollments that dealt damage."""
    query = select(Participant.character_id, Participant.enrollment).where(
        Participant.expedition_id == instance,
        Participant.contributed.is_(True),
    )
    return execute(database, query).all()


def begin(database, circle_id, leader, party_id, mission_id, scene_class, roster, now, duration):
    """Create one independent combat room and bind it to a confirmed roster."""
    query = insert(Expedition).values(
        circle_id=circle_id,
        leader=leader,
        party_id=party_id,
        mission_id=mission_id,
        scene_class=scene_class,
        started_at=now,
        deadline=now + duration,
    )
    instance = execute(database, query).inserted_primary_key[0]
    for character, enrollment in roster:
        execute(
            database, insert(Participant).values(expedition_id=instance, character_id=character, enrollment=enrollment)
        )
    return instance


def contribute(database, instance, role_id):
    """Record a verified hit keyed to this role's current combat run."""
    query = (
        update(Participant)
        .where(
            Participant.expedition_id == instance,
            Participant.character_id == role_id,
        )
        .values(contributed=True)
    )
    return execute(database, query).rowcount == 1


def finish(database, instance, qualified):
    """Settle a run once and distinguish valid contribution from mere entry."""
    query = (
        update(Expedition)
        .where(Expedition.id == instance, Expedition.result.is_(None))
        .values(
            result="cleared" if qualified else "failed",
        )
    )
    if execute(database, query).rowcount != 1:
        return False
    if qualified:
        execute(
            database,
            update(Participant)
            .where(
                Participant.expedition_id == instance,
                Participant.character_id.in_(qualified),
            )
            .values(qualified=True),
        )
    return True


def attending(database, role_id, scene_class, instance):
    """Check that the committed contributor is still living in this room."""
    query = (
        select(Role.character_id)
        .join(Stats, Stats.character_id == Role.character_id)
        .where(
            Role.character_id == role_id,
            Role.scene_class == scene_class,
            Role.scene_instance == instance,
            Stats.hp > 0,
        )
    )
    return execute(database, query).scalar_one_or_none() is not None
