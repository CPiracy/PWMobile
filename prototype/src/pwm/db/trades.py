"""Persist addressed tutorial offers within the shared campaign transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, case, insert, literal, or_, select, update
from sqlalchemy.orm import Mapped, aliased, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_index, create_table, named, run_ddl


class Offer(Base):
    """Terms are immutable after the sender selects the recipient."""

    __tablename__ = "local_trades"
    __table_args__ = (
        CheckConstraint("sender_id <> recipient_id AND give <> receive"),
        Index("local_trades_by_sender", "sender_id", "id"),
        Index("local_trades_by_recipient", "recipient_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey(Character.id))
    recipient_id: Mapped[int] = mapped_column(ForeignKey(Character.id))
    give: Mapped[str] = mapped_column(Text)
    receive: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[int]
    status: Mapped[str] = mapped_column(
        Text, CheckConstraint("status IN ('pending', 'accepted', 'cancelled')"), server_default="pending"
    )


def initialize(database):
    """Install both lookup indexes without implicitly committing an outer migration."""
    run_ddl(database, create_table(Offer))
    for index in sorted(Offer.__table__.indexes, key=lambda index: index.name):
        run_ddl(database, create_index(index))


def create(database, sender_id, recipient_id, give, receive, expires_at):
    """Insert terms only for two existing characters with distinct account owners."""
    recipient = aliased(Character)
    source = (
        select(Character.id, recipient.id, literal(give), literal(receive), literal(expires_at))
        .select_from(Character)
        .join(recipient, Character.account_id != recipient.account_id)
        .where(Character.id == sender_id, recipient.id == recipient_id)
    )
    table = Offer.__table__
    row = insert(table).from_select(["sender_id", "recipient_id", "give", "receive", "expires_at"], source)
    return named(database, row.returning(*table.columns)).fetchone()


def recent(database, character_id, now):
    """Show expiry at the current clock without rewriting settled offers."""
    status = case(((Offer.status == "pending") & (Offer.expires_at <= now), "expired"), else_=Offer.status)
    query = (
        select(
            Offer.id,
            Offer.sender_id,
            Offer.recipient_id,
            Offer.give,
            Offer.receive,
            Offer.expires_at,
            status.label("status"),
        )
        .where(or_(Offer.sender_id == character_id, Offer.recipient_id == character_id))
        .order_by(Offer.id.desc())
        .limit(20)
    )
    return named(database, query)


def find(database, character_id, offer_id, *, cancel):
    """Restrict acceptance to the recipient and cancellation to either participant."""
    participant = Offer.recipient_id == character_id
    if cancel:
        participant = or_(participant, Offer.sender_id == character_id)
    query = select(Offer.__table__).where(Offer.id == offer_id, participant)
    return named(database, query).fetchone()


def close(database, offer_id, status):
    """Require one pending offer to change before committing both players' assets."""
    statement = update(Offer.__table__).where(Offer.id == offer_id, Offer.status == "pending").values(status=status)
    change_one(database, statement, "Could not close the local trade offer")
