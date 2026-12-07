"""Persist addressed item offers for the standalone tutorial world."""

from sqlite3 import IntegrityError

from local_rules import require


ACTIONS = {"trade_offer", "trade_accept", "trade_cancel"}
OFFER_SECONDS = 300


def initialize(database):
    """Create the durable offers and participant lookup indexes.

    Args:
        database: SQLite connection used to initialize the local world.
    """
    database.executescript("""
        CREATE TABLE IF NOT EXISTS local_trades (
            id INTEGER PRIMARY KEY,
            sender_id INTEGER NOT NULL REFERENCES characters (id),
            recipient_id INTEGER NOT NULL REFERENCES characters (id),
            give TEXT NOT NULL,
            receive TEXT NOT NULL,
            expires_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'cancelled')),
            CHECK (sender_id <> recipient_id AND give <> receive)
        );
        CREATE INDEX IF NOT EXISTS local_trades_by_sender ON local_trades (sender_id, id);
        CREATE INDEX IF NOT EXISTS local_trades_by_recipient ON local_trades (recipient_id, id);
    """)


def parse_target(action, target, items):
    """Validate the immutable terms or identify an existing offer.

    Args:
        action: Validated trade action name.
        target: JSON target for the action.
        items: The tutorial catalogue, whose sellable items can be traded.
    Returns:
        An offer's normalized arguments or an existing offer ID.
    Raises:
        local_rules.RuleError: The target is invalid.
    """
    if action != "trade_offer":
        require(type(target) is int and 0 < target < 2**63, "invalid_target", 400)
        return target
    require(isinstance(target, dict) and target.keys() == {"role_id", "give", "receive"}, "invalid_target", 400)
    role_id, give, receive = (target[field] for field in ("role_id", "give", "receive"))
    tradable_items = {item for item, rules in items.items() if rules.get("sell")}
    require(type(role_id) is int and 0 < role_id < 2**63 and isinstance(give, str) and isinstance(receive, str)
            and give in tradable_items and receive in tradable_items and give != receive, "invalid_target", 400)
    return role_id, give, receive


def open_offer(database, sender_id, terms, now):
    """Save the sender's agreement to offer one item for one other item.

    Args:
        database: SQLite connection in the caller's write transaction.
        sender_id: Character offering an item.
        terms: Recipient character, offered item, and requested item.
        now: Current time in Unix seconds.
    Returns:
        The stored offer, including its expiry time.
    Raises:
        local_rules.RuleError: The recipient is unavailable or shares the sender's account.
    """
    recipient_id, give, receive = terms
    row = database.execute("""
        INSERT INTO local_trades (sender_id, recipient_id, give, receive, expires_at)
        SELECT sender.id, recipient.id, ?, ?, ? FROM characters AS sender, characters AS recipient
        WHERE sender.id = ? AND recipient.id = ? AND sender.account_id <> recipient.account_id
        RETURNING *
    """, (give, receive, now + OFFER_SECONDS, sender_id, recipient_id)).fetchone()
    require(row is not None, "character_not_found", 404)
    return dict(row)


def snapshot(database, character_id, now):
    """Read the selected character's recent offers with their current status.

    Args:
        database: SQLite connection for the authenticated role.
        character_id: Sender or recipient whose offers are requested.
        now: Current time in Unix seconds.
    Returns:
        The role's newest twenty offers, including expired and settled offers.
    """
    rows = database.execute("""
        SELECT id, sender_id, recipient_id, give, receive, expires_at,
            CASE WHEN status = 'pending' AND expires_at <= ? THEN 'expired' ELSE status END AS status
        FROM local_trades WHERE sender_id = ? OR recipient_id = ? ORDER BY id DESC LIMIT 20
    """, (now, character_id, character_id))
    return [dict(row) for row in rows]


def pending_offer(database, character_id, offer_id, now, *, cancel):
    """Load a live offer the selected role can accept or cancel.

    Args:
        database: SQLite connection in the caller's write transaction.
        character_id: Role making the decision.
        offer_id: Stored offer identifier.
        now: Current time in Unix seconds.
        cancel: Whether the sender may also make this decision.
    Returns:
        The authorized pending offer.
    Raises:
        local_rules.RuleError: The offer is unavailable, expired, or closed.
    """
    row = database.execute("""
        SELECT * FROM local_trades WHERE id = ? AND (recipient_id = ? OR (? AND sender_id = ?))
    """, (offer_id, character_id, cancel, character_id)).fetchone()
    require(row is not None, "trade_not_found", 404)
    require(row["status"] == "pending" and now < row["expires_at"], "trade_closed")
    return dict(row)


def close_offer(database, offer, status):
    """Record the terminal offer decision in the campaign's transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        offer: Previously authorized pending offer.
        status: Accepted or cancelled status.
    Returns:
        The resulting offer with its saved status.
    Raises:
        IntegrityError: The status was not durably recorded.
    """
    saved = database.execute("UPDATE local_trades SET status = ? WHERE id = ? AND status = 'pending'",
                             (status, offer["id"]))
    if saved.rowcount != 1:
        raise IntegrityError("Could not close the local trade offer")
    return {**offer, "status": status}
