"""Persist proposals and ceremony reservations in the current world transaction."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Text, case, delete, insert, or_, select, update
from sqlalchemy.orm import Mapped, aliased, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_table, execute, named, run_ddl, table_columns
from pwm.db.roles import Role
from pwm.db.schema import migration


class Partnership(Base):
    """Pending proposal or accepted partnership between two characters."""

    __tablename__ = "local_partnerships"
    __table_args__ = (
        CheckConstraint("proposer_id <> recipient_id"),
        CheckConstraint("accepted IN (0, 1)"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    proposer_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    recipient_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    accepted: Mapped[int] = mapped_column(server_default="0")
    expires_at: Mapped[float | None] = mapped_column(REAL)
    accepted_at: Mapped[int | None]


class Appointment(Base):
    """Ceremony reservation whose guest access ends with the partnership."""

    __tablename__ = "local_partnership_appointments"
    __table_args__ = (CheckConstraint("ends_at > starts_at"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    partnership_id: Mapped[int] = mapped_column(ForeignKey(Partnership.id, ondelete="CASCADE"))
    guest_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    starts_at: Mapped[int]
    ends_at: Mapped[int]


class Receipt(Base):
    """Original response for a reservation request, retained after cancellation."""

    __tablename__ = "local_partnership_appointment_receipts"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(Text, primary_key=True)
    guest_id: Mapped[int]
    response: Mapped[str] = mapped_column(Text)


SCHEMA = create_table(Partnership)
APPOINTMENTS = create_table(Appointment)
RECEIPTS = create_table(Receipt)


def initialize(database):
    """Create or migrate the local partnership table in the world database.

    An auto-incrementing ID identifies each proposal even after the roles
    decline or end it and make a new one. Existing proposals have no deadline.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        run_ddl(database, SCHEMA)
        columns = table_columns(database, Partnership.__tablename__)
        if "expires_at" not in columns:
            run_ddl(database, "ALTER TABLE local_partnerships ADD COLUMN expires_at REAL")
        if "accepted_at" not in columns:
            run_ddl(database, "ALTER TABLE local_partnerships ADD COLUMN accepted_at INTEGER")
        run_ddl(database, APPOINTMENTS)
        run_ddl(database, RECEIPTS)


def _member(role):
    """Find proposals involving a character in either capacity.

    Args:
        role: Character whose relationships are being queried.

    Returns:
        Predicate for membership in a partnership.
    """
    return or_(Partnership.proposer_id == role, Partnership.recipient_id == role)


def _participants(first, second):
    """Find commitments that would prevent a new partnership.

    Args:
        first: First character ID in this pair.
        second: Second character ID in this pair.

    Returns:
        Predicate for either character occupying either side.
    """
    return or_(Partnership.proposer_id.in_((first, second)), Partnership.recipient_id.in_((first, second)))


def _pair(first, second):
    """Match two partners in either proposal direction.

    Args:
        first: First character ID in this pair.
        second: Second character ID in this pair.

    Returns:
        Predicate requiring both characters.
    """
    return or_(
        (Partnership.proposer_id == first) & (Partnership.recipient_id == second),
        (Partnership.proposer_id == second) & (Partnership.recipient_id == first),
    )


def _live(now):
    """Keep permanent or still-valid partnership records.

    Args:
        now: Current world time in seconds.

    Returns:
        Predicate excluding records at or past their expiry.
    """
    return or_(Partnership.expires_at.is_(None), Partnership.expires_at > now)


def _other(role):
    """Resolve the partner of the selected character.

    Args:
        role: Character whose relationships are being queried.

    Returns:
        Column expression for the opposite participant.
    """
    return case((Partnership.proposer_id == role, Partnership.recipient_id), else_=Partnership.proposer_id)


def accepted(database, character_id):
    """Find a character's current partnership."""
    query = select(Partnership.id, Partnership.proposer_id, Partnership.recipient_id).where(
        Partnership.accepted == 1, _member(character_id)
    )
    return named(database, query).fetchone()


def confirmed_pair(database, first, second, partnership_id=None):
    """Verify both parties and, when settling a request, the original partnership."""
    query = select(Partnership.id).where(Partnership.accepted == 1, _pair(first, second))
    if partnership_id is not None:
        query = query.where(Partnership.id == partnership_id)
    return named(database, query).fetchone()


def partner_details(database, role):
    """Read the other partner with optional Global appearance fields."""
    query = (
        select(Character.id, Character.name, Partnership.accepted_at, Role.profession, Role.appearance)
        .select_from(Partnership)
        .join(Character, Character.id == _other(role))
        .outerjoin(Role, Role.character_id == Character.id)
        .where(Partnership.accepted == 1, _member(role))
    )
    return named(database, query).fetchone()


def incoming(database, sender, recipient, now):
    """Return the newest live pending proposal in the requested direction."""
    query = (
        select(Partnership.id)
        .where(
            Partnership.proposer_id == sender,
            Partnership.recipient_id == recipient,
            Partnership.accepted == 0,
            _live(now),
        )
        .order_by(Partnership.id.desc())
        .limit(1)
    )
    return named(database, query).fetchone()


def relationships(database, role, now):
    """Read all active partnerships and unexpired proposals for a character."""
    query = (
        select(
            Partnership.id, Partnership.proposer_id, Partnership.accepted, Character.id.label("role_id"), Character.name
        )
        .join(Character, Character.id == _other(role))
        .where(_member(role), _live(now))
        .order_by(Partnership.id)
    )
    return named(database, query)


def either_partnered(database, first, second):
    """Check that neither role is already committed to another partnership."""
    query = select(Partnership.id).where(Partnership.accepted == 1, _participants(first, second))
    return execute(database, query).fetchone() is not None


def proposal_exists(database, first, second, now):
    """Clear expired requests for this pair before checking for another invitation."""
    pair = _pair(first, second)
    execute(database, delete(Partnership).where(Partnership.expires_at <= now, pair))
    return execute(database, select(Partnership.id).where(pair)).fetchone() is not None


def propose(database, proposer, recipient, deadline):
    """Insert one proposal with its optional deadline."""
    statement = insert(Partnership).values(proposer_id=proposer, recipient_id=recipient, expires_at=deadline)
    change_one(database, statement, "Could not save partnership proposal")


def proposal(database, proposal_id, role, now):
    """Read a live proposal or accepted partnership only for a participant."""
    query = select(Partnership.proposer_id, Partnership.recipient_id, Partnership.accepted).where(
        Partnership.id == proposal_id, _member(role), _live(now)
    )
    return execute(database, query).fetchone()


def accept(database, partnership_id, first, second, now):
    """Confirm the partnership and remove outstanding proposals for both participants."""
    statement = (
        update(Partnership)
        .where(Partnership.id == partnership_id)
        .values(accepted=1, expires_at=None, accepted_at=int(now))
    )
    change_one(database, statement, "Could not save partnership change")
    execute(database, delete(Partnership).where(Partnership.accepted == 0, _participants(first, second)))


def remove(database, partnership_id):
    """Remove a proposal or end a confirmed partnership."""
    change_one(
        database, delete(Partnership).where(Partnership.id == partnership_id), "Could not save partnership change"
    )


def appointment(database, now):
    """Return the current or upcoming reservation in the shared calendar."""
    return named(database, select(Appointment.__table__).where(Appointment.ends_at > now)).fetchone()


def active_ceremony(database, role, now):
    """Find a ceremony visible to this partner or invited guest."""
    proposer, recipient = aliased(Character), aliased(Character)
    query = (
        select(
            Appointment.id,
            proposer.id.label("proposer_id"),
            proposer.name.label("proposer_name"),
            recipient.id.label("recipient_id"),
            recipient.name.label("recipient_name"),
        )
        .select_from(Appointment)
        .join(Partnership, Partnership.id == Appointment.partnership_id)
        .join(proposer, Partnership.proposer_id == proposer.id)
        .join(recipient, Partnership.recipient_id == recipient.id)
        .where(
            Partnership.accepted == 1,
            Appointment.starts_at <= now,
            Appointment.ends_at > now,
            or_(Appointment.guest_id == role, _member(role)),
        )
    )
    return named(database, query).fetchone()


def reserve(database, now, partnership_id, guest_id, starts_at, ends_at):
    """Replace expired reservations and return the new reservation ID."""
    execute(database, delete(Appointment).where(Appointment.ends_at <= now))
    statement = insert(Appointment).values(
        partnership_id=partnership_id, guest_id=guest_id, starts_at=starts_at, ends_at=ends_at
    )
    return change_one(database, statement, "Could not reserve partnership appointment").lastrowid


def cancel(database, appointment_id):
    """Remove a matching reservation and retain saved receipts."""
    statement = delete(Appointment).where(Appointment.id == appointment_id)
    change_one(database, statement, "Could not cancel partnership appointment")


def receipt(database, role, request):
    """Return the guest and response for a previous reservation request."""
    query = select(Receipt.guest_id, Receipt.response).where(
        Receipt.character_id == role, Receipt.request_id == request
    )
    return named(database, query).fetchone()


def save_receipt(database, role, request, guest, response):
    """Save a replayable result with the original guest."""
    statement = insert(Receipt).values(character_id=role, request_id=request, guest_id=guest, response=response)
    change_one(database, statement, "Could not save appointment receipt")
