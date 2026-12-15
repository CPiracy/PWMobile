"""Mailbox messages and transactional attachment delivery."""

from dataclasses import dataclass, replace
import re
import secrets
from sqlite3 import IntegrityError

import global_resale
from global_inventory import MAX_BAG_GUID, Stack, add_items, consume_item_stack, load_bag, positive_item_integer
from global_shop import BOUND_INGOTS, MAX_BALANCE, SILVER_COIN, YUANBAO, save_wallet_balance, wallet_balance
from global_wire import MAX_FRAME, blob, integer, scalar_fields
from local_rules import require


AUCTION_MAIL_BASE = 2**42
MARKET_MAIL_BASE = 2**48
MAIL_OPERATION = 10210
MAIL_UPDATE = 10041
MAIL_DELETE = 12524
OPEN_MAIL_STORE = 2147
DELETE = 0
CLAIM = 1
READ = 2
STORE = 3
MAIL_RETENTION_THRESHOLD = 50
DAY = 86400
MAIL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mail (
        guid INTEGER PRIMARY KEY,
        role_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        writer TEXT NOT NULL,
        content TEXT NOT NULL,
        sent_at INTEGER NOT NULL,
        item_id INTEGER,
        quantity INTEGER NOT NULL DEFAULT 0,
        silver INTEGER NOT NULL DEFAULT 0,
        read_at INTEGER NOT NULL DEFAULT 0,
        claimed INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER,
        bound INTEGER NOT NULL DEFAULT 0,
        deleted INTEGER NOT NULL DEFAULT 0,
        source_guid INTEGER,
        bound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (bound_ingots >= 0),
        favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
        unbound_ingots INTEGER NOT NULL DEFAULT 0 CHECK (unbound_ingots >= 0)
    )
"""
MAIL_COLUMNS = """
    SELECT guid, role_id, writer, content, sent_at, item_id, quantity, silver, read_at, claimed, expires_at, bound,
           bound_ingots, favorite, unbound_ingots
    FROM global_mail
    WHERE role_id = ? AND deleted = 0 AND sent_at <= ? AND (expires_at IS NULL OR expires_at > ?)
"""
PLAYER_SEND_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_player_mail (
        sender_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        request_id TEXT NOT NULL,
        recipient_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        stack_guid INTEGER NOT NULL,
        content TEXT NOT NULL,
        mail_guid INTEGER NOT NULL REFERENCES global_mail (guid) ON DELETE CASCADE,
        quantity INTEGER NOT NULL,
        PRIMARY KEY (sender_id, request_id)
    )
"""


@dataclass(frozen=True)
class Mail:
    guid: int
    role_id: int
    writer: str
    content: str
    sent_at: int
    item_id: int | None = None
    quantity: int = 0
    silver: int = 0
    read_at: int = 0
    claimed: bool = False
    expires_at: int | None = None
    bound: bool = False
    bound_ingots: int = 0
    favorite: bool = False
    unbound_ingots: int = 0

    @property
    def has_attachment(self):
        """Return whether the letter has an item or any currency to claim."""
        return (self.item_id is not None or self.silver > 0
                or self.bound_ingots > 0 or self.unbound_ingots > 0)

    def packet(self):
        """Encode a complete GC_MAIL_UPDATE; a partial update resets client attachments."""
        payload = (
            integer(1, self.guid)
            + integer(2, 0)
            + blob(4, self.writer.encode())
            + integer(5, self.sent_at)
            + integer(6, self.role_id)
            + integer(7, self.read_at)
            + blob(8, self.content.encode())
            + integer(19, self.claimed)
            + integer(20, self.favorite)
        )
        if self.silver:
            payload += integer(9, self.silver)
        if self.unbound_ingots:
            payload += integer(11, self.unbound_ingots)
        if self.bound_ingots:
            payload += integer(12, self.bound_ingots)
        if self.item_id is not None:
            stack = Stack(self.item_id, self.guid, self.bound, self.quantity)
            payload += blob(16, stack.packet() + integer(5, self.sent_at))
        return payload


@dataclass(frozen=True)
class MailClaim:
    mail: Mail
    slots: dict[int, Stack]
    balances: dict[int, int]


def _recover_transfer_sources(database):
    """Match unclaimed legacy attachments to their existing transfer receipts."""
    tables = {name for name, in database.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    database.execute("""
        UPDATE global_mail AS mail SET source_guid = receipt.stack_guid
        FROM lab_player_mail AS receipt
        WHERE mail.claimed = 0 AND mail.deleted = 0 AND mail.item_id IS NOT NULL
          AND receipt.mail_guid = mail.guid AND receipt.recipient_id = mail.role_id
          AND receipt.quantity = mail.quantity
    """)
    if {"global_auction_lots", "lab_auction_sales"} <= tables:
        database.execute("""
            UPDATE global_mail AS mail SET source_guid = lot.source_guid
            FROM global_auction_lots AS lot LEFT JOIN lab_auction_sales AS sale ON sale.lot_id = lot.id
            WHERE mail.guid = ? + lot.id AND mail.item_id = lot.item_id AND mail.quantity = lot.quantity
              AND mail.claimed = 0 AND mail.deleted = 0
              AND ((lot.cancelled_at IS NOT NULL AND mail.role_id = lot.owner_id AND mail.writer = 'World Auction')
                OR (mail.role_id = sale.buyer_id AND mail.writer = 'Local auction'))
        """, (AUCTION_MAIL_BASE,))
    if {"global_market_lots", "global_market_deals", "global_markets"} <= tables:
        database.execute("""
            UPDATE global_mail AS mail SET source_guid = lot.source_guid
            FROM global_market_lots AS lot JOIN global_markets AS shop ON shop.id = lot.market_id
            LEFT JOIN global_market_deals AS deal ON deal.lot_id = lot.id
            WHERE mail.writer = 'Riverside Market' AND mail.item_id = lot.item_id AND mail.quantity = lot.quantity
              AND mail.claimed = 0 AND mail.deleted = 0 AND lot.listed = 0
              AND ((mail.guid = ?1 + 3 * lot.id AND mail.role_id = deal.buyer_id)
                OR (mail.guid = ?1 + 3 * lot.id + 2 AND deal.id IS NULL AND mail.role_id = shop.owner_id))
        """, (MARKET_MAIL_BASE,))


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
    database.execute("CREATE INDEX IF NOT EXISTS global_mail_by_role ON global_mail (role_id)")


def parse_mail(config, bag, now):
    """Validate authored system letters before the server delivers them.

    Args:
        config: List of letters, or None to disable the local mailbox.
        bag: Backpack profile for validating item attachments.
        now: Current time in Unix seconds for validating delivery times.

    Returns:
        Validated letters in delivery order, or None when mail is disabled.

    Raises:
        ValueError: A letter has an invalid shape, identifier, time, or attachment.
    """
    if config is None:
        return None
    if not isinstance(config, list):
        raise ValueError("A mailbox profile requires a list of system deliveries")
    required = {"guid", "role_id", "writer", "content", "sent_at"}
    allowed = required | {"item_id", "quantity", "silver", "bound_ingots", "unbound_ingots"}
    deliveries = {}
    for entry in config:
        if not isinstance(entry, dict) or not required <= entry.keys() <= allowed:
            raise ValueError("A system delivery needs guid, role_id, writer, content and sent_at")
        mail = Mail(**entry)
        if not (type(mail.guid) is int and 0 < mail.guid <= MAX_BALANCE and positive_item_integer(mail.role_id)
                and type(mail.sent_at) is int and 0 < mail.sent_at <= now
                and all(type(amount) is int and 0 <= amount <= MAX_BALANCE
                        for amount in (mail.silver, mail.bound_ingots, mail.unbound_ingots))):
            raise ValueError("Invalid system delivery identifiers, time or currency")
        if (not isinstance(mail.writer, str) or not mail.writer.strip() or not isinstance(mail.content, str)
                or len(mail.writer.encode()) + len(mail.content.encode()) >= MAX_FRAME - 128):
            raise ValueError("Mail writer and content must fit one game frame")
        if mail.item_id is None:
            if "quantity" in entry:
                raise ValueError("A mail quantity requires an item")
        elif (bag is None or not positive_item_integer(mail.item_id) or mail.item_id not in bag.items
              or not positive_item_integer(mail.quantity)):
            raise ValueError("Invalid mail attachment or item missing from backpack catalogue")
        if mail.item_id is not None:
            mail = replace(mail, bound=bag.items[mail.item_id].bound)
        if mail.guid in deliveries:
            raise ValueError("Duplicate mail GUID in system deliveries")
        deliveries[mail.guid] = mail
    return tuple(sorted(deliveries.values(), key=lambda mail: (mail.sent_at, mail.guid)))


def mail_arguments(payload):
    operation = None
    guids = []
    try:
        for field, value in scalar_fields(payload, wire_types={1: 0, 2: 0}):
            if field == 1:
                if operation is not None or value not in (DELETE, CLAIM, READ, STORE):
                    return None
                operation = value
            elif 0 < value <= MAX_BALANCE:
                guids.append(value)
            else:
                return None
    except (IndexError, ValueError):
        return None
    return (operation, tuple(dict.fromkeys(guids))) if operation is not None and guids else None


def deliver(database, mail, *, source_guid=None):
    """Insert one system delivery and preserve existing deletion markers.

    Args:
        database: SQLite connection used by the caller's transaction.
        mail: Delivery to persist, identified by its GUID.
        source_guid: Original stack identifier for transfers of existing items.

    Returns:
        True when inserted, or False when the same delivery already exists.

    Raises:
        IntegrityError: A new delivery was not inserted.
        ValueError: The GUID already belongs to a different delivery.
    """
    delivery = (mail.role_id, mail.writer, mail.content, mail.sent_at, mail.item_id, mail.quantity,
                mail.silver, mail.bound_ingots, mail.unbound_ingots, source_guid)
    previous = database.execute("""
        SELECT role_id, writer, content, sent_at, item_id, quantity, silver, bound_ingots, unbound_ingots, source_guid
        FROM global_mail WHERE guid = ?
    """, (mail.guid,)).fetchone()
    if previous is not None:
        if tuple(previous) != delivery:
            raise ValueError(f"Mail GUID {mail.guid} already belongs to a different delivery")
        return False

    count = database.execute("""
        SELECT COUNT(*) FROM global_mail
        WHERE role_id = ? AND deleted = 0 AND sent_at <= ?
          AND (expires_at IS NULL OR expires_at > ?)
    """, (mail.role_id, mail.sent_at, mail.sent_at)).fetchone()[0]
    expires_at = None
    if count >= MAIL_RETENTION_THRESHOLD:
        retention = 21 if mail.bound_ingots or mail.unbound_ingots else (10 if mail.has_attachment else 4)
        expires_at = mail.sent_at + retention * DAY
    saved = database.execute("""
        INSERT INTO global_mail (
            guid, role_id, writer, content, sent_at, item_id, quantity, silver, bound_ingots, unbound_ingots,
            source_guid, expires_at, bound
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (mail.guid, *delivery, expires_at, mail.bound))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save mail delivery")
    return True


def allocate_mail_guid(database):
    """Choose an unused delivery ID inside the caller's write transaction."""
    mail_guid = (1 << 44) + secrets.randbelow(1 << 42)
    while database.execute("SELECT 1 FROM global_mail WHERE guid = ?", (mail_guid,)).fetchone() is not None:
        mail_guid = (1 << 44) + secrets.randbelow(1 << 42)
    return mail_guid


def send_player_attachment(database, account_id, role_id, bag, body, now, *, starting_silver):
    """Send one unbound stack or silver and save its repeatable receipt.

    The caller wraps the sender's inventory or wallet, the recipient's
    letter, and the receipt in one write transaction. The receipt refers
    to the stored silver amount and reserves stack GUID zero for currency
    so existing item receipts remain readable without a schema migration.

    Args:
        database: Mail and inventory connection in a write transaction.
        account_id: Account in the authenticated sender's session.
        role_id: Sender role owned by the account.
        bag: Backpack profile for item attachments, if available.
        body: Recipient, attachment, message and request identifier.
        now: Time to record on the letter in Unix seconds.
        starting_silver: Balance of a role without a saved silver row.

    Returns:
        The receipt, changed bag slots and wallet balances, and the new
        letter and its recipient account when a delivery is created.

    Raises:
        RuleError: The input, sender, recipient, or attachment is unavailable.
        IntegrityError: A write needed to deliver the attachment failed.
    """
    is_currency = "silver" in body
    attachment_key = "silver" if is_currency else "stack_guid"
    receipt_key = "silver" if is_currency else "quantity"
    recipient_id, amount = body.get("recipient_id"), body.get(attachment_key)
    content, request_id = body.get("message"), body.get("request_id")
    limit = MAX_BALANCE if is_currency else MAX_BAG_GUID
    require(body.keys() == {"recipient_id", attachment_key, "message", "request_id"}
            and positive_item_integer(recipient_id) and type(amount) is int and 0 < amount <= limit
            and isinstance(content, str) and 0 < len(content) <= 512 and content.isprintable()
            and isinstance(request_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id),
            "invalid_mail_request", 400)
    require(is_currency or bag is not None, "mail_unavailable", 404)
    guid, silver = (0, amount) if is_currency else (amount, 0)
    sender = database.execute("""
        SELECT characters.name FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """, (role_id, account_id)).fetchone()
    require(sender is not None, "character_not_found", 404)
    previous = database.execute("""
        SELECT sent.recipient_id, sent.stack_guid, sent.content, letter.silver, sent.mail_guid, sent.quantity
        FROM lab_player_mail AS sent JOIN global_mail AS letter ON letter.guid = sent.mail_guid
        WHERE sent.sender_id = ? AND sent.request_id = ?
    """, (role_id, request_id)).fetchone()
    if previous is not None:
        require(tuple(previous)[:4] == (recipient_id, guid, content, silver), "mail_request_conflict")
        return {"recipient_id": recipient_id, "mail_guid": previous["mail_guid"],
                receipt_key: previous[receipt_key]}, {}, {}, None, None
    require(recipient_id != role_id, "mail_recipient_unavailable")
    recipient = database.execute("""
        SELECT account_id FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ?
    """, (recipient_id,)).fetchone()
    require(recipient is not None, "mail_recipient_unavailable", 404)
    mail_guid = allocate_mail_guid(database)
    mail = Mail(mail_guid, recipient_id, sender["name"], content, now, silver=silver)
    slots, balances = {}, {}
    if is_currency:
        remaining = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - silver
        require(remaining >= 0, "mail_insufficient_silver")
        save_wallet_balance(database, role_id, SILVER_COIN, remaining)
        balances[SILVER_COIN] = remaining
    else:
        selected = next(((slot, item) for slot, item in load_bag(database, role_id).items() if item.guid == guid), None)
        require(selected is not None, "mail_stack_unavailable", 404)
        slot, stack = selected
        require(not stack.bound and stack.item_id in bag.items and slot < bag.slots, "mail_stack_unavailable")
        mail = replace(mail, item_id=stack.item_id, quantity=stack.quantity)
        slots = consume_item_stack(database, role_id, slot, stack, stack.quantity)
    if not deliver(database, mail, source_guid=None if is_currency else guid):
        raise IntegrityError("Could not save player mail")
    if not is_currency:
        until = global_resale.deadline(database, guid)
        if until > now:
            global_resale.restrict(database, mail_guid, until, kind="mail")
    saved = database.execute("""
        INSERT INTO lab_player_mail (sender_id, request_id, recipient_id, stack_guid, content, mail_guid, quantity)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (role_id, request_id, recipient_id, guid, content, mail_guid, mail.quantity))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save player mail receipt")
    receipt = {"recipient_id": recipient_id, "mail_guid": mail_guid, receipt_key: silver if is_currency else mail.quantity}
    return receipt, slots, balances, mail, recipient[0]


def inbox(database, role_id, now):
    return [Mail(*row) for row in database.execute(MAIL_COLUMNS + " ORDER BY sent_at DESC, guid DESC",
                                                   (role_id, now, now))]


def find_mail(database, role_id, guid, now):
    row = database.execute(MAIL_COLUMNS + " AND guid = ?", (role_id, now, now, guid)).fetchone()
    return Mail(*row) if row is not None else None


def read(database, role_id, guid, now):
    """Mark one active owned letter as read.

    Check that SQLite saved the read time before returning the new state.
    A failed write must let the caller roll back the entire selection.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Owner of the letter.
        guid: Identifier of the active letter.
        now: Current time in Unix seconds.

    Returns:
        The letter after the operation, or None when unavailable.

    Raises:
        IntegrityError: The read time could not be saved.
    """
    mail = find_mail(database, role_id, guid, now)
    if mail is None or mail.read_at:
        return mail
    updated = database.execute("UPDATE global_mail SET read_at = ? WHERE guid = ?", (now, guid))
    if updated.rowcount != 1:
        raise IntegrityError("Could not save mail read time")
    return replace(mail, read_at=now)


def toggle_favorite(database, role_id, guid, now):
    """Toggle the favorite mark on one active owned letter.

    Check the persisted change so the caller can roll back all changes
    when one letter in the selection fails to update.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Owner of the letter.
        guid: Identifier of the active letter.
        now: Current time in Unix seconds for the expiration check.

    Returns:
        The letter with its new favorite mark, or None when unavailable.

    Raises:
        IntegrityError: The favorite mark could not be saved.
    """
    mail = find_mail(database, role_id, guid, now)
    if mail is None:
        return None
    favorite = not mail.favorite
    updated = database.execute("UPDATE global_mail SET favorite = ? WHERE guid = ?", (favorite, guid))
    if updated.rowcount != 1:
        raise IntegrityError("Could not save mail favorite mark")
    return replace(mail, favorite=favorite)


def delete(database, role_id, guid, now):
    """Record deletion of one active letter in the caller's transaction.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Owner requesting deletion.
        guid: Identifier of the active letter.
        now: Current time in Unix seconds for the expiration check.

    Returns:
        True when deleted, or False when deletion is unavailable.

    Raises:
        IntegrityError: The deletion could not be recorded.
    """
    mail = find_mail(database, role_id, guid, now)
    if mail is None or (mail.has_attachment and not mail.claimed):
        return False
    updated = database.execute("UPDATE global_mail SET deleted = 1 WHERE guid = ? AND deleted = 0", (guid,))
    if updated.rowcount != 1:
        raise IntegrityError("Could not record mail deletion")
    return True


def restore_sack(database, role_id, bag, mail, source_guid):
    """Restore a transferred empty Sack without assigning it a new identity."""
    if mail.quantity != 1 or not 0 < source_guid <= MAX_BAG_GUID:
        return None
    locations = {"global_bag", "global_equipment", "global_depot", "global_account_storage",
                 "global_guild_storage", "global_kitbag", "global_equipped_container"}
    tables = {name for name, in database.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    for table in locations & tables:
        if database.execute(f"SELECT 1 FROM {table} WHERE guid = ?", (source_guid,)).fetchone():
            return None
    occupied = load_bag(database, role_id)
    slot = next((i for i in range(bag.slots) if i not in occupied), None)
    if slot is None:
        return None
    saved = database.execute("""
        INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity) VALUES (?, ?, ?, ?, ?, 1)
    """, (source_guid, role_id, slot, mail.item_id, mail.bound))
    if saved.rowcount != 1:
        raise IntegrityError("Could not restore the mailed Sack")
    return {slot: Stack(mail.item_id, source_guid, bool(mail.bound), 1)}


def claim(database, role_id, guid, now, bag, wallet_defaults):
    """Grant the attachment from one active letter.

    Validate capacity and balances before recording the claim. Treat a
    skipped claim update as a write failure so the caller rolls back both
    the inventory and the wallet changes.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Recipient requesting the attachment.
        guid: Identifier of the active letter.
        now: Current time in Unix seconds for the expiration check.
        bag: Backpack profile, if item attachments are enabled.
        wallet_defaults: Initial balances by currency type.

    Returns:
        Updated letter, slots, and balances, or None when the claim is unavailable.

    Raises:
        IntegrityError: The claim could not be recorded for the letter.
    """
    mail = find_mail(database, role_id, guid, now)
    if mail is None or mail.claimed or not mail.has_attachment:
        return None
    balances = {
        currency: wallet_balance(database, role_id, currency, wallet_defaults.get(currency, 0)) + amount
        for currency, amount in ((SILVER_COIN, mail.silver), (YUANBAO, mail.unbound_ingots),
                                 (BOUND_INGOTS, mail.bound_ingots))
        if amount
    }
    if any(balance > MAX_BALANCE for balance in balances.values()):
        return None
    slots = {}
    if mail.item_id is not None:
        if bag is None or mail.item_id not in bag.items:
            return None
        source_guid, = database.execute("SELECT source_guid FROM global_mail WHERE guid = ?", (guid,)).fetchone()
        if (source_guid is not None and bag.container and bag.container.native_sack_slot
                and bag.container.item_id == mail.item_id):
            slots = restore_sack(database, role_id, bag, mail, source_guid)
        else:
            slots = add_items(database, role_id, bag, mail.item_id, mail.quantity, bound=bool(mail.bound))
        if slots is None:
            return None
        until = global_resale.deadline(database, guid, kind="mail")
        if until > now:
            for stack in slots.values():
                global_resale.restrict(database, stack.guid, until)
    for currency, balance in balances.items():
        save_wallet_balance(database, role_id, currency, balance)
    updated = database.execute("UPDATE global_mail SET claimed = 1 WHERE guid = ? AND claimed = 0", (guid,))
    if updated.rowcount != 1:
        raise IntegrityError("Could not record the mail attachment claim")
    return MailClaim(replace(mail, claimed=True), slots, balances)
