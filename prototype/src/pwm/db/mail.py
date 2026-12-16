"""Persist letters and durable player-transfer receipts in the same transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, func, insert, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_index, create_table, execute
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
    tables = {name for (name,) in database.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    database.execute("""
        UPDATE global_mail AS mail SET source_guid = receipt.stack_guid
        FROM lab_player_mail AS receipt
        WHERE mail.claimed = 0 AND mail.deleted = 0 AND mail.item_id IS NOT NULL
          AND receipt.mail_guid = mail.guid AND receipt.recipient_id = mail.role_id
          AND receipt.quantity = mail.quantity
    """)
    if {"global_auction_lots", "lab_auction_sales"} <= tables:
        database.execute(
            """
            UPDATE global_mail AS mail SET source_guid = lot.source_guid
            FROM global_auction_lots AS lot LEFT JOIN lab_auction_sales AS sale ON sale.lot_id = lot.id
            WHERE mail.guid = ? + lot.id AND mail.item_id = lot.item_id AND mail.quantity = lot.quantity
              AND mail.claimed = 0 AND mail.deleted = 0
              AND ((lot.cancelled_at IS NOT NULL AND mail.role_id = lot.owner_id AND mail.writer = 'World Auction')
                OR (mail.role_id = sale.buyer_id AND mail.writer = 'Local auction'))
        """,
            (AUCTION_MAIL_BASE,),
        )
    if {"global_market_lots", "global_market_deals", "global_markets"} <= tables:
        database.execute(
            """
            UPDATE global_mail AS mail SET source_guid = lot.source_guid
            FROM global_market_lots AS lot JOIN global_markets AS shop ON shop.id = lot.market_id
            LEFT JOIN global_market_deals AS deal ON deal.lot_id = lot.id
            WHERE mail.writer = 'Riverside Market' AND mail.item_id = lot.item_id AND mail.quantity = lot.quantity
              AND mail.claimed = 0 AND mail.deleted = 0 AND lot.listed = 0
              AND ((mail.guid = ?1 + 3 * lot.id AND mail.role_id = deal.buyer_id)
                OR (mail.guid = ?1 + 3 * lot.id + 2 AND deal.id IS NULL AND mail.role_id = shop.owner_id))
        """,
            (MARKET_MAIL_BASE,),
        )


def initialize_mail(database):
    """Create the mailbox and add missing columns without rewriting existing letters.

    Args:
        database: SQLite connection used for schema initialization.
    """
    database.execute(MAIL_SCHEMA)
    database.execute(PLAYER_SEND_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_mail)")}
    if "source_guid" not in columns:
        database.execute("ALTER TABLE global_mail ADD COLUMN source_guid INTEGER")
        _recover_transfer_sources(database)
    if "bound_ingots" not in columns:
        database.execute("""
            ALTER TABLE global_mail ADD COLUMN bound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (bound_ingots >= 0)
        """)
    if "favorite" not in columns:
        database.execute("""
            ALTER TABLE global_mail ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1))
        """)
    if "unbound_ingots" not in columns:
        database.execute("""
            ALTER TABLE global_mail ADD COLUMN unbound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (unbound_ingots >= 0)
        """)
    database.execute(_BY_ROLE)
