"""Persist invitations and task offers for an opted-in mentorship board."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import create_index, create_table, execute, named, partial_index, run_ddl, upsert


class Relationship(Base):
    """Keep retired invitations so a retry cannot re-open them."""

    __tablename__ = "local_mentor_relationships"
    __table_args__ = (
        CheckConstraint("mentor_id <> apprentice_id"),
        CheckConstraint("status IN ('pending', 'active', 'closed')"),
        UniqueConstraint("mentor_id", "request_key"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mentor_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    apprentice_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    request_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="pending")


class TaskOffer(Base):
    """Record explicit enrollment in one mentor attempt."""

    __tablename__ = "local_mentor_task_offers"
    __table_args__ = (
        CheckConstraint("status IN ('offered', 'enrolled', 'closed')"),
        UniqueConstraint("mentor_id", "request_key"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    relationship_id: Mapped[int] = mapped_column(ForeignKey(Relationship.id, ondelete="CASCADE"))
    mentor_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    apprentice_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    mission_id: Mapped[int]
    request_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="offered")


_PAIRS, _OFFERS = Relationship.__table__, TaskOffer.__table__
_SCHEMA = (
    create_table(Relationship),
    create_table(TaskOffer),
    create_index(
        partial_index(
            "one_open_mentor_per_apprentice",
            Relationship.apprentice_id,
            where=Relationship.status != "closed",
            unique=True,
        )
    ),
    create_index(
        Index(
            "one_mentor_enrollment_per_mission",
            TaskOffer.apprentice_id,
            TaskOffer.mission_id,
            unique=True,
            sqlite_where=TaskOffer.status == "enrolled",
            postgresql_where=TaskOffer.status == "enrolled",
        )
    ),
    create_index(
        Index(
            "one_open_offer_per_relationship_mission",
            TaskOffer.relationship_id,
            TaskOffer.mission_id,
            unique=True,
            sqlite_where=TaskOffer.status != "closed",
            postgresql_where=TaskOffer.status != "closed",
        )
    ),
)


def initialize(database):
    """Install the pilot tables inside the world startup transaction."""
    for statement in _SCHEMA:
        run_ddl(database, statement)


def relationship(database, relationship_id):
    """Lock the selected relationship while checking or changing its offers."""
    statement = select(_PAIRS).where(_PAIRS.c.id == relationship_id).with_for_update()
    return named(database, statement).one_or_none()


def offer(database, offer_id):
    """Return one scoped proposal for the requested ID."""
    return named(database, select(_OFFERS).where(_OFFERS.c.id == offer_id)).one_or_none()


def invite(database, mentor_id, apprentice_id, request_key):
    """Reserve one pending or active mentorship and reject prior request keys."""
    invitation = upsert(database, Relationship).values(
        mentor_id=mentor_id,
        apprentice_id=apprentice_id,
        request_key=request_key,
    )
    return execute(database, invitation.on_conflict_do_nothing()).rowcount == 1


def change_relationship(database, relationship_id, old, updated):
    """Change an invitation only from the caller's observed state."""
    changed = (
        execute(
            database,
            update(_PAIRS)
            .where(
                _PAIRS.c.id == relationship_id,
                _PAIRS.c.status == old,
            )
            .values(status=updated),
        ).rowcount
        == 1
    )
    if changed and updated == "closed":
        execute(
            database,
            update(_OFFERS)
            .where(
                _OFFERS.c.relationship_id == relationship_id,
                _OFFERS.c.status == "offered",
            )
            .values(status="closed"),
        )
    return changed


def publish(database, pair, mission_id, request_key):
    """Offer a quest with no active enrollment for the apprentice.

    Args:
        database: Transaction holding the mentor relationship and eligibility check.
        pair: Active relationship that owns the proposal.
        mission_id: Quest that the apprentice may start.
        request_key: One-use request identity chosen by the mentor.

    Returns:
        Whether the proposal was created.
    """
    if enrolled(database, pair.apprentice_id, mission_id):
        return False
    proposal = upsert(database, TaskOffer).values(
        relationship_id=pair.id,
        mentor_id=pair.mentor_id,
        apprentice_id=pair.apprentice_id,
        mission_id=mission_id,
        request_key=request_key,
    )
    return execute(database, proposal.on_conflict_do_nothing()).rowcount == 1


def enroll(database, offer_id):
    """Mark the still open assignment before creating its quest progress."""
    return (
        execute(
            database,
            update(_OFFERS)
            .where(
                _OFFERS.c.id == offer_id,
                _OFFERS.c.status == "offered",
            )
            .values(status="enrolled"),
        ).rowcount
        == 1
    )


def enrolled(database, apprentice_id, mission_id):
    """Check that the apprentice has an enrolled assignment for this quest."""
    return (
        execute(
            database,
            select(_OFFERS.c.id).where(
                _OFFERS.c.apprentice_id == apprentice_id,
                _OFFERS.c.mission_id == mission_id,
                _OFFERS.c.status == "enrolled",
            ),
        ).scalar_one_or_none()
        is not None
    )


def close_enrolled_attempt(database, apprentice_id, mission_id):
    """Close the current enrollment in the same transaction as the mission payout."""
    statement = (
        update(_OFFERS)
        .where(
            _OFFERS.c.apprentice_id == apprentice_id,
            _OFFERS.c.mission_id == mission_id,
            _OFFERS.c.status == "enrolled",
        )
        .values(status="closed")
    )
    return execute(database, statement).rowcount == 1


def snapshot(database, role_id):
    """Show invitations and proposals visible to either party, without request keys."""
    result = {}
    for label, table, fields in (
        ("relationships", _PAIRS, ("id", "mentor_id", "apprentice_id", "status")),
        ("offers", _OFFERS, ("id", "relationship_id", "mentor_id", "apprentice_id", "mission_id", "status")),
    ):
        query = (
            select(*(table.c[key] for key in fields))
            .where(
                or_(table.c.mentor_id == role_id, table.c.apprentice_id == role_id),
                table.c.status != "closed",
            )
            .order_by(table.c.id)
        )
        result[label] = [dict(row) for row in named(database, query)]
    return result
