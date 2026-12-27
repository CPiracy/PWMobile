"""Persist local battlefield and social deduction rounds."""

from sqlalchemy import ForeignKey, insert, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import execute


class Match(Base):
    """The authoritative stage, clock, flags and final result of one instance."""

    __tablename__ = "global_activity_matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int]
    scene_class: Mapped[int]
    deadline: Mapped[int]
    ready_at: Mapped[int | None]
    meeting_until: Mapped[int | None]
    meeting_role: Mapped[int | None]
    result: Mapped[int | None]
    score_a: Mapped[int] = mapped_column(default=0)
    score_b: Mapped[int] = mapped_column(default=0)
    flag_side: Mapped[int] = mapped_column(default=0)
    flag_owner: Mapped[int | None]
    channel_role: Mapped[int | None]
    channel_at: Mapped[int | None]


class Member(Base):
    """A fixed roster entry with match-local health and evidence of participation."""

    __tablename__ = "global_activity_match_members"
    match_id: Mapped[int] = mapped_column(ForeignKey(Match.id), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    side: Mapped[int]
    guild_id: Mapped[int | None]
    coalition_id: Mapped[int | None]
    health: Mapped[int]
    assigned: Mapped[bool] = mapped_column(default=False)
    entered: Mapped[bool] = mapped_column(default=False)
    withdrew: Mapped[bool] = mapped_column(default=False)
    contributed: Mapped[bool] = mapped_column(default=False)
    qualified: Mapped[bool] = mapped_column(default=False)
    vote: Mapped[int | None]
    next_hit_ms: Mapped[int] = mapped_column(default=0)
    recover_at: Mapped[int | None]


class Briefing(Base):
    """A client introduction acknowledged by the actual activity menu."""

    __tablename__ = "global_activity_match_briefings"
    role_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)


def briefing_seen(db, role_id, mission_id):
    """Check the account's own persistent introduction."""
    statement = select(Briefing.role_id).where(Briefing.role_id == role_id, Briefing.mission_id == mission_id)
    return execute(db, statement).scalar_one_or_none() is not None


def brief(db, role_id, mission_id):
    """Record the introduction idempotently inside the request transaction."""
    if not briefing_seen(db, role_id, mission_id):
        execute(db, insert(Briefing).values(role_id=role_id, mission_id=mission_id))


def match(db, instance):
    """Find one stored round by the assigned scene instance."""
    return execute(db, select(*Match.__table__.columns).where(Match.id == instance)).mappings().one_or_none()


def members(db, instance):
    """Return all signed roles in one immutable roster."""
    statement = select(*Member.__table__.columns).where(Member.match_id == instance).order_by(Member.role_id)
    return {row["role_id"]: row for row in execute(db, statement).mappings()}


def pending(db, role_id, mission_id, now):
    """Read the specific ready assignment of a role that has not withdrawn."""
    statement = (
        select(*Match.__table__.columns)
        .join(Member, Member.match_id == Match.id)
        .where(
            Member.role_id == role_id,
            Member.withdrew.is_(False),
            Match.mission_id == mission_id,
            Match.result.is_(None),
            Match.deadline > now,
        )
        .order_by(Match.id.desc())
        .limit(1)
    )
    return execute(db, statement).mappings().one_or_none()


def begin(db, mission_id, scene_class, roster, deadline):
    """Create one ready match and persist its assigned roles in the same transaction."""
    instance = execute(
        db, insert(Match).values(mission_id=mission_id, scene_class=scene_class, deadline=deadline)
    ).inserted_primary_key[0]
    execute(db, insert(Member).values([dict(member, match_id=instance) for member in roster]))
    return instance


def update_match(db, instance, **values):
    """Advance the existing active round; a settled result is immutable."""
    statement = update(Match).where(Match.id == instance, Match.result.is_(None)).values(values)
    return execute(db, statement).rowcount == 1


def update_member(db, instance, role_id, **values):
    """Update participation or game state for one enrolled role."""
    statement = update(Member).where(Member.match_id == instance, Member.role_id == role_id).values(values)
    return execute(db, statement).rowcount == 1


def reset_votes(db, instance):
    """Start an independent meeting without retaining previous ballots."""
    execute(db, update(Member).where(Member.match_id == instance).values(vote=None))
