"""Mailbox messages and transactional attachment delivery."""

import re
import secrets
from dataclasses import dataclass, replace

from pwm.db import mail as store
from pwm.db import resale as global_resale
from pwm.db.errors import IntegrityError
from pwm.db.mail import AUCTION_MAIL_BASE as AUCTION_MAIL_BASE
from pwm.db.mail import MAIL_SCHEMA as MAIL_SCHEMA
from pwm.db.mail import MARKET_MAIL_BASE as MARKET_MAIL_BASE
from pwm.db.mail import PLAYER_SEND_SCHEMA as PLAYER_SEND_SCHEMA
from pwm.db.mail import initialize_mail as initialize_mail
from pwm.game.global_inventory import (
    MAX_BAG_GUID,
    Stack,
    add_items,
    consume_item_stack,
    load_bag,
    positive_item_integer,
    restore_sack,
)
from pwm.game.global_shop import BOUND_INGOTS, MAX_BALANCE, SILVER_COIN, YUANBAO, save_wallet_balance, wallet_balance
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, field_values
from pwm.protocol.global_wire import MAX_FRAME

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
        return self.item_id is not None or self.silver > 0 or self.bound_ingots > 0 or self.unbound_ingots > 0

    def packet(self):
        """Encode a complete GC_MAIL_UPDATE; a partial update resets client attachments."""
        message = command_type(MAIL_UPDATE)
        payload = message(
            f1=self.guid,
            f2=0,
            f4=self.writer,
            f5=self.sent_at,
            f6=self.role_id,
            f7=self.read_at,
            f8=self.content,
            f19=self.claimed,
            f20=self.favorite,
        ).SerializeToString()
        if self.has_attachment:
            item = None
            if self.item_id is not None:
                stack = Stack(self.item_id, self.guid, self.bound, self.quantity)
                item = stack.item_fields() | {"f5": self.sent_at}
            payload += message(
                f9=self.silver or None, f11=self.unbound_ingots or None, f12=self.bound_ingots or None, f16=item
            ).SerializeToString()
        return payload


@dataclass(frozen=True)
class MailClaim:
    mail: Mail
    slots: dict[int, Stack]
    balances: dict[int, int]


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
        if not (
            type(mail.guid) is int
            and 0 < mail.guid <= MAX_BALANCE
            and positive_item_integer(mail.role_id)
            and type(mail.sent_at) is int
            and 0 < mail.sent_at <= now
            and all(
                type(amount) is int and 0 <= amount <= MAX_BALANCE
                for amount in (mail.silver, mail.bound_ingots, mail.unbound_ingots)
            )
        ):
            raise ValueError("Invalid system delivery identifiers, time or currency")
        if (
            not isinstance(mail.writer, str)
            or not mail.writer.strip()
            or not isinstance(mail.content, str)
            or len(mail.writer.encode()) + len(mail.content.encode()) >= MAX_FRAME - 128
        ):
            raise ValueError("Mail writer and content must fit one game frame")
        if mail.item_id is None:
            if "quantity" in entry:
                raise ValueError("A mail quantity requires an item")
        elif (
            bag is None
            or not positive_item_integer(mail.item_id)
            or mail.item_id not in bag.items
            or not positive_item_integer(mail.quantity)
        ):
            raise ValueError("Invalid mail attachment or item missing from backpack catalogue")
        if mail.item_id is not None:
            mail = replace(mail, bound=bag.items[mail.item_id].bound)
        if mail.guid in deliveries:
            raise ValueError("Duplicate mail GUID in system deliveries")
        deliveries[mail.guid] = mail
    return tuple(sorted(deliveries.values(), key=lambda mail: (mail.sent_at, mail.guid)))


def mail_arguments(payload, *, decoded=None):
    """Validate the operation once and retain the original order of distinct letters."""
    values = field_values(MAIL_OPERATION, payload, decoded=decoded)
    if not values or values.keys() != {1, 2} or values[1] not in (DELETE, CLAIM, READ, STORE):
        return None
    if not all(0 < guid <= MAX_BALANCE for guid in values[2]):
        return None
    return values[1], tuple(dict.fromkeys(values[2]))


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
    delivery = (
        mail.role_id,
        mail.writer,
        mail.content,
        mail.sent_at,
        mail.item_id,
        mail.quantity,
        mail.silver,
        mail.bound_ingots,
        mail.unbound_ingots,
        source_guid,
    )
    previous = store.existing_delivery(database, mail.guid)
    if previous is not None:
        if tuple(previous) != delivery:
            raise ValueError(f"Mail GUID {mail.guid} already belongs to a different delivery")
        return False

    count = store.visible_count(database, mail.role_id, mail.sent_at)
    expires_at = None
    if count >= MAIL_RETENTION_THRESHOLD:
        retention = 21 if mail.bound_ingots or mail.unbound_ingots else (10 if mail.has_attachment else 4)
        expires_at = mail.sent_at + retention * DAY
    store.save_letter(database, mail, source_guid, expires_at)
    return True


def allocate_mail_guid(database):
    """Choose an unused delivery ID inside the caller's write transaction."""
    mail_guid = (1 << 44) + secrets.randbelow(1 << 42)
    while store.guid_in_use(database, mail_guid):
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
    require(
        body.keys() == {"recipient_id", attachment_key, "message", "request_id"}
        and positive_item_integer(recipient_id)
        and type(amount) is int
        and 0 < amount <= limit
        and isinstance(content, str)
        and 0 < len(content) <= 512
        and content.isprintable()
        and isinstance(request_id, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id),
        "invalid_mail_request",
        400,
    )
    require(is_currency or bag is not None, "mail_unavailable", 404)
    guid, silver = (0, amount) if is_currency else (amount, 0)
    sender = store.sender_name(database, role_id, account_id)
    require(sender is not None, "character_not_found", 404)
    previous = store.prior_transfer(database, role_id, request_id)
    if previous is not None:
        require(tuple(previous)[:4] == (recipient_id, guid, content, silver), "mail_request_conflict")
        return (
            {
                "recipient_id": recipient_id,
                "mail_guid": previous[4],
                receipt_key: previous[3] if is_currency else previous[5],
            },
            {},
            {},
            None,
            None,
        )
    require(recipient_id != role_id, "mail_recipient_unavailable")
    recipient = store.recipient_account(database, recipient_id)
    require(recipient is not None, "mail_recipient_unavailable", 404)
    mail_guid = allocate_mail_guid(database)
    mail = Mail(mail_guid, recipient_id, sender, content, now, silver=silver)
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
    store.save_transfer(database, role_id, request_id, guid, mail)
    receipt = {
        "recipient_id": recipient_id,
        "mail_guid": mail_guid,
        receipt_key: silver if is_currency else mail.quantity,
    }
    return receipt, slots, balances, mail, recipient


def inbox(database, role_id, now):
    """Read the character's current inbox.

    Args:
        database: Transaction owned by the calling operation.
        role_id: ID of the affected character.
        now: Current world time in seconds.

    Returns:
        Messages visible to this character at the supplied time.
    """
    return [Mail(*row) for row in store.inbox(database, role_id, now)]


def find_mail(database, role_id, guid, now):
    """Find one visible message for its intended owner.

    Args:
        database: Transaction owned by the calling operation.
        role_id: ID of the affected character.
        guid: Message identifier requested by the character.
        now: Current world time in seconds.

    Returns:
        The matching message, or None when unavailable.
    """
    row = store.find(database, role_id, guid, now)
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
    store.mark_read(database, guid, now)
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
    store.mark_favorite(database, guid, favorite)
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
    store.mark_deleted(database, guid)
    return True


def accepts_attachment(bag, item_id, quantity, *, has_source=False):
    """Check whether an item letter can ever be claimed with this catalog.

    Args:
        bag: Current inventory profile, or None when inventory is unavailable.
        item_id: Attachment item identifier.
        quantity: Units in one indivisible claim.
        has_source: Whether the letter preserves the original stack identifier.

    Returns:
        Whether an empty backpack can accept this grant. A transferred native
        sack must retain its identity and cannot be split into several sacks.
    """
    if bag is None or item_id not in bag.items or not positive_item_integer(quantity):
        return False
    if has_source and bag.container and bag.container.native_sack_slot and bag.container.item_id == item_id:
        return quantity == 1
    return quantity <= bag.items[item_id].max_stack * bag.slots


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
        for currency, amount in (
            (SILVER_COIN, mail.silver),
            (YUANBAO, mail.unbound_ingots),
            (BOUND_INGOTS, mail.bound_ingots),
        )
        if amount
    }
    if any(balance > MAX_BALANCE for balance in balances.values()):
        return None
    slots = {}
    if mail.item_id is not None:
        source_guid = store.source_stack(database, guid)
        if not accepts_attachment(bag, mail.item_id, mail.quantity, has_source=source_guid is not None):
            return None
        if (
            source_guid is not None
            and bag.container
            and bag.container.native_sack_slot
            and bag.container.item_id == mail.item_id
        ):
            slots = restore_sack(database, role_id, bag, mail.item_id, source_guid, bound=mail.bound)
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
    store.mark_claimed(database, guid)
    return MailClaim(replace(mail, claimed=True), slots, balances)
