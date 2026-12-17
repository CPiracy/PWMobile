"""Persist letters and durable player-transfer receipts in the same transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, and_, func, insert, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.listings import Listing, Sale
from pwm.db.market import DealRecord, LotRecord, MarketRecord
from pwm.db.query import change_one, create_index, create_table, execute, run_ddl, table_columns, table_names
from pwm.db.roles import Role

AUCTION_MAIL_BASE = 2**42
MARKET_MAIL_BASE = 2**48


class Letter(Base):
    """Mailbox entries retain their identity after deletion or attachment collection."""

    __tablename__ = "global_mail"

    guid: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    writer: Mapped[str]
    content: Mapped[str]
    sent_at: Mapped[int]
    item_id: Mapped[int | None]
    quantity: Mapped[int] = mapped_column(server_default="0")
    silver: Mapped[int] = mapped_column(server_default="0")
    read_at: Mapped[int] = mapped_column(server_default="0")
    claimed: Mapped[int] = mapped_column(server_default="0")
    expires_at: Mapped[int | None]
    bound: Mapped[int] = mapped_column(server_default="0")
    deleted: Mapped[int] = mapped_column(server_default="0")
    source_guid: Mapped[int | None]
    bound_ingots: Mapped[int] = mapped_column(CheckConstraint("bound_ingots >= 0"), server_default="0")
    favorite: Mapped[int] = mapped_column(CheckConstraint("favorite IN (0, 1)"), server_default="0")
    unbound_ingots: Mapped[int] = mapped_column(CheckConstraint("unbound_ingots >= 0"), server_default="0")


class Transfer(Base):
    """One idempotency key per sender, independent of the delivery's visibility."""

    __tablename__ = "lab_player_mail"

    sender_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"))
    stack_guid: Mapped[int]
    content: Mapped[str]
    mail_guid: Mapped[int] = mapped_column(ForeignKey(Letter.guid, ondelete="CASCADE"))
    quantity: Mapped[int]


MAIL_SCHEMA = create_table(Letter)
PLAYER_SEND_SCHEMA = create_table(Transfer)
_BY_ROLE = create_index(Index("global_mail_by_role", Letter.role_id))
_LETTERS = select(
    Letter.guid,
    Letter.role_id,
    Letter.writer,
    Letter.content,
    Letter.sent_at,
    Letter.item_id,
    Letter.quantity,
    Letter.silver,
    Letter.read_at,
    Letter.claimed,
    Letter.expires_at,
    Letter.bound,
    Letter.bound_ingots,
    Letter.favorite,
    Letter.unbound_ingots,
)


def _visible(role_id, now):
    """Restrict a mailbox to live, delivered letters.

    Args:
        role_id: ID of the affected character.
        now: Current world time in seconds.

    Returns:
        Predicates shared by retention checks and the visible inbox.
    """
    return (
        Letter.role_id == role_id,
        Letter.deleted == 0,
        Letter.sent_at <= now,
        or_(Letter.expires_at.is_(None), Letter.expires_at > now),
    )


def visible_count(database, role_id, now):
    """Count only live deliveries for the retention policy."""
    query = select(func.count()).select_from(Letter).where(*_visible(role_id, now))
    return execute(database, query).fetchone()[0]


def inbox(database, role_id, now):
    """Return live deliveries in stable newest-first order."""
    query = _LETTERS.where(*_visible(role_id, now)).order_by(Letter.sent_at.desc(), Letter.guid.desc())
    return execute(database, query)


def find(database, role_id, guid, now):
    """Read an active letter owned by the recipient."""
    return execute(database, _LETTERS.where(*_visible(role_id, now), Letter.guid == guid)).fetchone()


def existing_delivery(database, guid):
    """Read the immutable payload even after the player deleted a letter."""
    query = select(
        Letter.role_id,
        Letter.writer,
        Letter.content,
        Letter.sent_at,
        Letter.item_id,
        Letter.quantity,
        Letter.silver,
        Letter.bound_ingots,
        Letter.unbound_ingots,
        Letter.source_guid,
    ).where(Letter.guid == guid)
    return execute(database, query).fetchone()


def save_letter(database, mail, source_guid, expires_at):
    """Save a newly issued letter without inheriting read, favorite or claimed state."""
    query = insert(Letter).values(
        guid=mail.guid,
        role_id=mail.role_id,
        writer=mail.writer,
        content=mail.content,
        sent_at=mail.sent_at,
        item_id=mail.item_id,
        quantity=mail.quantity,
        silver=mail.silver,
        bound_ingots=mail.bound_ingots,
        unbound_ingots=mail.unbound_ingots,
        source_guid=source_guid,
        expires_at=expires_at,
        bound=mail.bound,
    )
    change_one(database, query, "Could not save mail delivery")


def guid_in_use(database, guid):
    """Check all mail, including expired and deleted entries."""
    return execute(database, select(Letter.guid).where(Letter.guid == guid)).fetchone() is not None


def source_stack(database, guid):
    """Read the original GUID of a transferred container."""
    return execute(database, select(Letter.source_guid).where(Letter.guid == guid)).fetchone()[0]


def sender_name(database, role_id, account_id):
    """Check ownership and obtain the sender's display name."""
    query = (
        select(Character.name)
        .join(Role, Role.character_id == Character.id)
        .where(Character.id == role_id, Character.account_id == account_id)
    )
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def recipient_account(database, role_id):
    """Locate the destination of a letter even if the recipient is offline."""
    query = select(Character.account_id).join(Role, Role.character_id == Character.id).where(Character.id == role_id)
    row = execute(database, query).fetchone()
    return row[0] if row is not None else None


def prior_transfer(database, sender_id, request_id):
    """Read both the requested attachment and the original response."""
    query = (
        select(
            Transfer.recipient_id,
            Transfer.stack_guid,
            Transfer.content,
            Letter.silver,
            Transfer.mail_guid,
            Transfer.quantity,
        )
        .join(Letter)
        .where(Transfer.sender_id == sender_id, Transfer.request_id == request_id)
    )
    return execute(database, query).fetchone()


def save_transfer(database, sender_id, request_id, guid, mail):
    """Reserve this request ID in the transaction debiting the sender."""
    query = insert(Transfer).values(
        sender_id=sender_id,
        request_id=request_id,
        recipient_id=mail.role_id,
        stack_guid=guid,
        content=mail.content,
        mail_guid=mail.guid,
        quantity=mail.quantity,
    )
    change_one(database, query, "Could not save player mail receipt")


def mark_read(database, guid, now):
    """Persist the first read time of a visible letter."""
    query = update(Letter).where(Letter.guid == guid, Letter.read_at == 0).values(read_at=now)
    change_one(database, query, "Could not save mail read time")


def mark_favorite(database, guid, favorite):
    """Store the requested favorite state."""
    query = update(Letter).where(Letter.guid == guid).values(favorite=favorite)
    change_one(database, query, "Could not save mail favorite mark")


def mark_deleted(database, guid):
    """Hide the letter while retaining the delivery identity."""
    query = update(Letter).where(Letter.guid == guid, Letter.deleted == 0).values(deleted=1)
    change_one(database, query, "Could not record mail deletion")


def mark_claimed(database, guid):
    """Fail the attachment transaction if the letter has already paid out."""
    query = update(Letter).where(Letter.guid == guid, Letter.claimed == 0).values(claimed=1)
    change_one(database, query, "Could not record the mail attachment claim")


def _recover_transfer_sources(database):
    """Match unclaimed legacy attachments to their existing transfer receipts."""
    pending = update(Letter.__table__).where(Letter.claimed == 0, Letter.deleted == 0, Letter.item_id.is_not(None))
    player = pending.where(
        Transfer.mail_guid == Letter.guid, Transfer.recipient_id == Letter.role_id, Transfer.quantity == Letter.quantity
    )
    execute(database, player.values(source_guid=Transfer.stack_guid))

    tables = table_names(database)
    if {Listing.__tablename__, Sale.__tablename__} <= tables:
        auction = (
            select(
                Listing.id,
                Listing.owner_id,
                Listing.item_id,
                Listing.quantity,
                Listing.source_guid,
                Listing.cancelled_at,
                Sale.buyer_id,
            )
            .select_from(Listing)
            .outerjoin(Sale, Sale.lot_id == Listing.id)
            .subquery()
        ).c
        cancelled = and_(
            auction.cancelled_at.is_not(None), Letter.role_id == auction.owner_id, Letter.writer == "World Auction"
        )
        sold = and_(Letter.role_id == auction.buyer_id, Letter.writer == "Local auction")
        restore = pending.where(
            Letter.guid == AUCTION_MAIL_BASE + auction.id,
            Letter.item_id == auction.item_id,
            Letter.quantity == auction.quantity,
            or_(cancelled, sold),
        )
        execute(database, restore.values(source_guid=auction.source_guid))

    if {LotRecord.__tablename__, DealRecord.__tablename__, MarketRecord.__tablename__} <= tables:
        market = (
            select(
                LotRecord.id,
                LotRecord.item_id,
                LotRecord.quantity,
                LotRecord.source_guid,
                MarketRecord.owner_id,
                DealRecord.id.label("deal"),
                DealRecord.buyer_id,
            )
            .select_from(LotRecord)
            .join(MarketRecord, MarketRecord.id == LotRecord.market_id)
            .outerjoin(DealRecord, DealRecord.lot_id == LotRecord.id)
            .where(LotRecord.listed == 0)
            .subquery()
        ).c
        delivery = MARKET_MAIL_BASE + 3 * market.id
        sold = and_(Letter.guid == delivery, Letter.role_id == market.buyer_id)
        returned = and_(Letter.guid == delivery + 2, market.deal.is_(None), Letter.role_id == market.owner_id)
        restore = pending.where(
            Letter.writer == "Riverside Market",
            Letter.item_id == market.item_id,
            Letter.quantity == market.quantity,
            or_(sold, returned),
        )
        execute(database, restore.values(source_guid=market.source_guid))


def initialize_mail(database):
    """Create the mailbox and add missing columns without rewriting existing letters.

    Args:
        database: Current world session or offline SQLite connection.
    """
    run_ddl(database, MAIL_SCHEMA)
    run_ddl(database, PLAYER_SEND_SCHEMA)
    columns = table_columns(database, Letter.__tablename__)
    if "source_guid" not in columns:
        run_ddl(database, "ALTER TABLE global_mail ADD COLUMN source_guid INTEGER")
        _recover_transfer_sources(database)
    if "bound_ingots" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_mail ADD COLUMN bound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (bound_ingots >= 0)
        """,
        )
    if "favorite" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_mail ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1))
        """,
        )
    if "unbound_ingots" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_mail ADD COLUMN unbound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (unbound_ingots >= 0)
        """,
        )
    run_ddl(database, _BY_ROLE)
