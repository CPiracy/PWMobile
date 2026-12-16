"""Synthetic auction bid holds and delivery, separate from the fixed-price auction."""

from dataclasses import replace
from random import sample
from sqlite3 import IntegrityError

from pwm.game.global_depot import guild_storage_eligible, store_guild_reward
from pwm.game.global_inventory import (
    MAX_BAG_GUID,
    MAX_ITEM_INTEGER,
    BagItem,
    add_items,
    consume_item_stack,
    owned_bag_stack,
    positive_item_integer,
    restore_sack,
)
from pwm.game.global_resale import deadline as resale_deadline
from pwm.game.global_shop import MAX_BALANCE, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import DAY_SECONDS, next_world_reset
from pwm.game.local_guild import membership
from pwm.game.local_rules import require

BID_CREDIT_CURRENCY = -1
MAX_BID_CREDITS = MAX_ITEM_INTEGER
WORLD_BID_GUID_BASE = 2**52
GUILD_LEAGUE_MEMBERSHIP_SECONDS = 86_400
GUILD_LEAGUE_OPENING_SECONDS = 60
SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS lab_auction_bid_lots (
        id INTEGER PRIMARY KEY,
        owner_id INTEGER NOT NULL REFERENCES global_roles (character_id),
        expires_at INTEGER NOT NULL,
        opens_at INTEGER NOT NULL DEFAULT 0,
        bidder_id INTEGER REFERENCES global_roles (character_id),
        amount INTEGER NOT NULL DEFAULT 0,
        closed_at INTEGER,
        guild_id INTEGER CHECK (guild_id > 0),
        CHECK ((bidder_id IS NULL AND amount = 0)
            OR (bidder_id IS NOT NULL AND amount BETWEEN 1 AND {MAX_BID_CREDITS})),
        CHECK (closed_at IS NULL OR bidder_id IS NULL)
    )
"""
DELIVERY_SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS lab_auction_bid_deliveries (
        lot_id INTEGER PRIMARY KEY REFERENCES lab_auction_bid_lots (id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND {MAX_ITEM_INTEGER}),
        sack_guid INTEGER,
        recipient_id INTEGER REFERENCES global_roles (character_id),
        price INTEGER CHECK (price BETWEEN 0 AND {MAX_BID_CREDITS}),
        CHECK ((recipient_id IS NULL) = (price IS NULL))
    )
"""


def initialize(database):
    """Initialize the bid tables and keep older lots unrestricted.

    Keep the captured guild ID after a guild dissolves so an outstanding
    hold remains settleable by the seller.

    Args:
        database: Connection used to initialize the synthetic profile.
    """
    database.execute(SCHEMA)
    database.execute(DELIVERY_SCHEMA)
    if "sack_guid" not in {row[1] for row in database.execute("PRAGMA table_info(lab_auction_bid_deliveries)")}:
        database.execute("ALTER TABLE lab_auction_bid_deliveries ADD COLUMN sack_guid INTEGER")
    database.execute("""
        CREATE TABLE IF NOT EXISTS lab_auction_event_shares (
            lot_id INTEGER NOT NULL REFERENCES lab_auction_bid_deliveries (lot_id) ON DELETE CASCADE,
            role_id INTEGER NOT NULL REFERENCES global_roles (character_id),
            PRIMARY KEY (lot_id, role_id)
        )
    """)
    database.execute("""
        CREATE TABLE IF NOT EXISTS lab_auction_event_rewards (
            event_key TEXT PRIMARY KEY,
            lot_id INTEGER NOT NULL UNIQUE REFERENCES lab_auction_bid_deliveries (lot_id) ON DELETE CASCADE,
            guild_id INTEGER NOT NULL,
            exclusive INTEGER NOT NULL CHECK (exclusive IN (0, 1)),
            world_duration INTEGER NOT NULL CHECK (world_duration > 0),
            world_opens INTEGER NOT NULL,
            guild_until INTEGER NOT NULL
        )
    """)
    if "payout" not in {row[1] for row in database.execute("PRAGMA table_info(lab_auction_event_shares)")}:
        database.execute("ALTER TABLE lab_auction_event_shares ADD COLUMN payout INTEGER CHECK (payout >= 0)")
    columns = {row[1] for row in database.execute("PRAGMA table_info(lab_auction_bid_lots)")}
    if "guild_id" not in columns:
        database.execute("ALTER TABLE lab_auction_bid_lots ADD COLUMN guild_id INTEGER CHECK (guild_id > 0)")
    if "opens_at" not in columns:
        database.execute("ALTER TABLE lab_auction_bid_lots ADD COLUMN opens_at INTEGER NOT NULL DEFAULT 0")


def create_bid_lot(
    database, owner_id, expires_at, clock, *, bag=None, item_guid=None, guild_only=False, event_participants=None
):
    """Create a synthetic lot and optionally hold one of the owner's items.

    A new guild lot becomes bid-eligible one minute after posting. The same
    transaction samples posting time and reserves the offered item.

    Args:
        database: Synthetic profile connection outside a transaction.
        owner_id: Role creating the lot.
        expires_at: Future expiration time in Unix seconds.
        clock: Callable returning Unix seconds after the write transaction begins.
        bag: Catalogue of backpack items accepted by the synthetic profile.
        item_guid: Optional unbound backpack stack from which to hold one item.
        guild_only: Whether to scope the lot to the seller's current guild.
        event_participants: Optional roster captured by the event at completion.
    Returns:
        The identifier of the new bid lot.
    Raises:
        RuleError: The expiry, owner, or requested item is ineligible.
        sqlite3.Error: The lot could not be saved.
    """
    database.execute("BEGIN IMMEDIATE")
    with database:
        now = int(clock())
        require(type(expires_at) is int and now < expires_at <= MAX_BALANCE, "invalid_auction_expiry", 400)
        _require_role(database, owner_id)
        guild_id = None
        opens_at = 0
        if guild_only:
            member = membership(database, owner_id)
            require(member is not None, "guild_membership_required", 403)
            guild_id = member["id"]
            opens_at = min(expires_at, now + GUILD_LEAGUE_OPENING_SECONDS)
        if event_participants is not None:
            require(
                guild_only
                and item_guid is not None
                and isinstance(event_participants, (list, tuple))
                and event_participants
                and all(positive_item_integer(role) for role in event_participants)
                and len(set(event_participants)) == len(event_participants),
                "invalid_event_roster",
                400,
            )
            for role in event_participants:
                _require_role(database, role)
        if item_guid is not None:
            require(type(item_guid) is int and 0 < item_guid <= MAX_BAG_GUID, "invalid_auction_item_guid", 400)
            require(bag is not None, "auction_bid_delivery_unavailable")
            selected = owned_bag_stack(database, owner_id, item_guid)
            require(selected is not None, "auction_bid_item_not_found", 404)
            slot, stack = selected
            require(
                not stack.bound and stack.item_id in bag.items and resale_deadline(database, item_guid) <= now,
                "auction_bid_item_ineligible",
            )
        saved = database.execute(
            """
            INSERT INTO lab_auction_bid_lots (owner_id, expires_at, guild_id, opens_at) VALUES (?, ?, ?, ?)
        """,
            (owner_id, expires_at, guild_id, opens_at),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid lot")
        if item_guid is not None:
            sack = bag.container and bag.container.native_sack_slot and stack.item_id == bag.container.item_id
            held = database.execute(
                """
                INSERT INTO lab_auction_bid_deliveries (lot_id, item_id, sack_guid) VALUES (?, ?, ?)
            """,
                (saved.lastrowid, stack.item_id, stack.guid if sack else None),
            )
            if held.rowcount != 1:
                raise IntegrityError("Could not save auction bid delivery")
            if event_participants:
                recorded = database.executemany(
                    "INSERT INTO lab_auction_event_shares (lot_id, role_id) VALUES (?, ?)",
                    [(saved.lastrowid, role) for role in event_participants],
                )
                if recorded.rowcount != len(event_participants):
                    raise IntegrityError("Incomplete auction event roster")
            consume_item_stack(database, owner_id, slot, stack, 1)
    return saved.lastrowid


def create_event_reward(
    database, key, guild_id, participants, item_id, bag, now, expires_at, *, exclusive, world_duration
):
    """Record a unique reward and its beneficiaries inside the event transaction."""
    if not database.in_transaction:
        raise IntegrityError("Event reward requires a settlement transaction")
    require(
        isinstance(key, str)
        and key.strip()
        and positive_item_integer(guild_id)
        and type(exclusive) is bool
        and positive_item_integer(world_duration)
        and type(now) is int
        and type(expires_at) is int
        and 0 <= now < expires_at
        and expires_at <= MAX_BALANCE - DAY_SECONDS - world_duration,
        "invalid_event_schedule",
        400,
    )
    require(
        isinstance(participants, (list, tuple))
        and participants
        and all(positive_item_integer(role) for role in participants)
        and len(set(participants)) == len(participants),
        "invalid_event_roster",
        400,
    )
    roster = sorted(participants)
    previous = database.execute(
        """
        SELECT e.lot_id, e.guild_id, e.exclusive, e.world_duration, d.item_id, e.guild_until
        FROM lab_auction_event_rewards e JOIN lab_auction_bid_deliveries d ON d.lot_id = e.lot_id
        WHERE e.event_key = ?
    """,
        (key,),
    ).fetchone()
    if previous:
        saved = [
            r[0]
            for r in database.execute(
                "SELECT role_id FROM lab_auction_event_shares WHERE lot_id = ? ORDER BY role_id", (previous[0],)
            )
        ]
        require(
            tuple(previous[1:]) == (guild_id, exclusive, world_duration, item_id, expires_at) and roster == saved,
            "event_reward_conflict",
        )
        return previous[0]
    require(
        positive_item_integer(item_id) and guild_storage_eligible(bag, item_id) and not bag.items[item_id].bound,
        "auction_bid_item_ineligible",
    )
    for role in roster:
        _require_role(database, role)
    lot = database.execute(
        """
        INSERT INTO lab_auction_bid_lots (owner_id, expires_at, guild_id, opens_at) VALUES (?, ?, ?, ?)
    """,
        (roster[0], expires_at, guild_id, min(expires_at, now + GUILD_LEAGUE_OPENING_SECONDS)),
    )
    if lot.rowcount != 1:
        raise IntegrityError("Missing event lot")
    lot_id = lot.lastrowid
    delivery = database.execute(
        "INSERT INTO lab_auction_bid_deliveries (lot_id, item_id) VALUES (?, ?)", (lot_id, item_id)
    )
    event = database.execute(
        """
        INSERT INTO lab_auction_event_rewards
            (event_key, lot_id, guild_id, exclusive, world_duration, guild_until, world_opens)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """,
        (key, lot_id, guild_id, exclusive, world_duration, expires_at, next_world_reset(expires_at)),
    )
    shares = database.executemany(
        "INSERT INTO lab_auction_event_shares (lot_id, role_id) VALUES (?, ?)", [(lot_id, role) for role in roster]
    )
    if delivery.rowcount != 1 or event.rowcount != 1 or shares.rowcount != len(roster):
        raise IntegrityError("Incomplete event reward")
    return lot_id


def advance_event_rewards(database, now, *, bag=None, guild_storage_slots=None, guild_id=None):
    """Process unsold event rewards once using the scheduled reset, even after downtime."""
    if not database.in_transaction:
        raise IntegrityError("Event transition requires a settlement transaction")
    due = database.execute(
        """
        SELECT l.id, l.guild_id, e.guild_id, e.exclusive, e.world_duration, e.world_opens, d.item_id
        FROM lab_auction_event_rewards e JOIN lab_auction_bid_lots l ON l.id = e.lot_id
        JOIN lab_auction_bid_deliveries d ON d.lot_id = l.id
        WHERE l.bidder_id IS NULL AND l.closed_at IS NULL AND l.expires_at <= ?
          AND (? IS NULL OR e.guild_id = ?) ORDER BY l.expires_at, l.id
    """,
        (now, guild_id, guild_id),
    ).fetchall()
    for lot_id, private, owner, exclusive, duration, opens, item_id in due:
        if not exclusive:
            if private is not None:
                if now < opens:
                    continue
                moved = database.execute(
                    """
                    UPDATE lab_auction_bid_lots SET guild_id = NULL, opens_at = ?, expires_at = ? WHERE id = ?
                """,
                    (opens, opens + duration, lot_id),
                )
                if moved.rowcount != 1:
                    raise IntegrityError("Missing event reward transition")
            if now < opens + duration or bag is None or not guild_storage_eligible(bag, item_id):
                continue
            if not store_guild_reward(database, owner, item_id, guild_storage_slots):
                continue
        changed = database.execute("UPDATE lab_auction_bid_lots SET closed_at = ? WHERE id = ?", (now, lot_id))
        if changed.rowcount != 1:
            raise IntegrityError("Missing event reward closure")


def read_bid_lot(database, lot_id):
    """Read the state of a synthetic bid lot in one statement.

    Derive the closure outcome of an item lot from its saved deadline,
    closure time, and delivery price so existing receipts need no migration.

    Args:
        database: Connection to the synthetic profile.
        lot_id: Identifier of the bid lot.
    Returns:
        The lot state, or None if the identifier does not exist.
    """
    lot = database.execute(
        """
        SELECT l.id, l.owner_id, l.expires_at, l.bidder_id, l.amount, l.closed_at,
               d.item_id, d.recipient_id, d.price, l.guild_id
        FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
        WHERE l.id = ?
    """,
        (lot_id,),
    ).fetchone()
    if lot is None:
        return None
    fields = ("lot_id", "owner_id", "expires_at", "bidder_id", "amount", "closed_at")
    state = dict(zip(fields, lot[:6], strict=True))
    item, recipient, price, guild_id = lot[6:]
    if item is not None:
        state["delivery"] = {"item_id": item, "recipient_id": recipient, "price": price}
        if state["closed_at"] is not None and price is None:
            state["closure"] = "reclaimed" if guild_id is not None else "guild_storage"
        if state["closed_at"] is not None and price is not None:
            if state["closed_at"] < state["expires_at"]:
                state["closure"] = "cancelled"
            else:
                state["closure"] = "sold" if price > 0 else "expired"
    if guild_id is not None:
        state["guild_id"] = guild_id
    return state


def read_bid_lot_for(database, lot_id, role_id, *, role_selected):
    """Read one lot if its current scope permits the role to see it.

    Read the lot and the membership in the same SQLite snapshot.

    Args:
        database: Connection outside a transaction.
        lot_id: Identifier of the bid lot.
        role_id: Role requesting the lot.
        role_selected: Whether the session currently selected this role.

    Returns:
        The visible lot state.

    Raises:
        RuleError: The lot is missing or outside the role's scope.
    """
    with database:
        database.execute("BEGIN")
        lot = read_bid_lot(database, lot_id)
        require(
            lot is not None and _can_view(database, lot.get("guild_id"), lot["owner_id"], role_id, role_selected),
            "auction_lot_unavailable",
            404,
        )
    return lot


def active_guild_item_lots(database, guild_id, now):
    """Read active item holds for one guild within the caller's snapshot.

    Args:
        database: Connection that already read the viewer's accepted membership.
        guild_id: Guild captured in the local bidding ledger.
        now: Unix time used to exclude expired holds.

    Returns:
        A cursor over the matching lots in creation order.
    """
    return database.execute(
        """
        SELECT l.id, l.owner_id, l.expires_at, l.bidder_id, l.amount,
               d.item_id, bidder.name AS bidder_name
        FROM lab_auction_bid_lots AS l
        JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
        LEFT JOIN characters AS bidder ON bidder.id = l.bidder_id
        WHERE l.guild_id = ? AND l.closed_at IS NULL AND l.expires_at > ?
        ORDER BY l.id
    """,
        (guild_id, now),
    )


def item_lot(database, lot_id, guild_id):
    """Read one item lot and its current bid or saved settlement receipt.

    Args:
        database: Connection holding the caller's current auction snapshot.
        lot_id: Identifies one item in the authored bid ledger.
        guild_id: Current guild ID, or None for the separate World lane.

    Returns:
        The visible lot row, or None when missing, cancelled, or outside this scope.
    """
    return database.execute(
        """
        SELECT l.id, l.owner_id, l.expires_at, l.closed_at, d.item_id,
               bidder.id AS bidder_id, bidder.name AS bidder_name, COALESCE(d.price, l.amount) AS amount
        FROM lab_auction_bid_lots AS l
        JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
        LEFT JOIN characters AS bidder ON bidder.id = CASE WHEN d.price > 0 THEN d.recipient_id ELSE l.bidder_id END
        WHERE l.guild_id IS ? AND l.id = ? AND (l.closed_at IS NULL OR l.closed_at >= l.expires_at)
    """,
        (guild_id, lot_id),
    ).fetchone()


def active_world_item_lots(database, now):
    """Read active non-guild item lots for the opt-in World view.

    Args:
        database: Connection that already opened a consistent read snapshot.
        now: Unix time used to exclude expired lots.

    Returns:
        A cursor over active World lots in creation order.
    """
    return database.execute(
        """
        SELECT l.id, l.owner_id, l.expires_at, l.bidder_id, l.amount,
               d.item_id, bidder.name AS bidder_name
        FROM lab_auction_bid_lots AS l
        JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
        LEFT JOIN characters AS bidder ON bidder.id = l.bidder_id
        WHERE l.guild_id IS NULL AND l.closed_at IS NULL AND l.expires_at > ?
        ORDER BY l.id
    """,
        (now,),
    )


def sale_history(database, role_id):
    """Read completed bid sales for the seller or the winning buyer.

    The saved delivery identifies the buyer after the leading bid is cleared
    and preserves access to the receipt after either role leaves the guild.

    Args:
        database: Connection to the synthetic profile.
        role_id: Role whose ownership has been checked.

    Returns:
        Saved sales and the role's side, newest first.
    """
    fields = {
        "lot_id": "lot_id",
        "item_id": "item_id",
        "price": "price",
        "closed_at": "purchased_at",
        "guild_id": "guild_id",
        "side": "side",
    }
    history = [
        {key: row[field] for key, field in fields.items() if row[field] is not None}
        for row in sale_rows(database, role_id)
    ]
    events = database.execute(
        """
        SELECT l.id AS lot_id, d.item_id, e.guild_id, d.price, l.closed_at,
               CASE WHEN d.recipient_id = :role THEN 'buyer' ELSE 'participant' END AS side,
               own.payout, d.price - (
                   SELECT sum(s.payout) FROM lab_auction_event_shares s WHERE s.lot_id = l.id
               ) AS fee
        FROM lab_auction_event_rewards e
        JOIN lab_auction_bid_lots l ON l.id = e.lot_id
        JOIN lab_auction_bid_deliveries d ON d.lot_id = l.id
        LEFT JOIN lab_auction_event_shares own ON own.lot_id = l.id AND own.role_id = :role
        WHERE l.closed_at IS NOT NULL AND d.price > 0 AND (d.recipient_id = :role OR own.role_id IS NOT NULL)
    """,
        {"role": role_id},
    )
    for row in events:
        history.append({k: v for k, v in dict(row).items() if v is not None} | {"currency": BID_CREDIT_CURRENCY})
    return sorted(history, key=lambda row: (row["closed_at"], row["lot_id"]), reverse=True)


def sale_rows(database, role_id):
    """Stream the role's completed bid sales with their counterpart information.

    A receipt identifies the buyer after the active hold was cleared. Sale
    history remains available to both participants after they leave the guild.

    Args:
        database: Connection to the authored bid ledger.
        role_id: Role entitled to its own settlements.

    Returns:
        Bid sales from newest to oldest, excluding cancelled and unsold lots.
    """
    return database.execute(
        """
        SELECT l.id AS lot_id, d.item_id, d.price, l.closed_at AS purchased_at, l.guild_id,
               CASE WHEN l.owner_id = :role_id THEN 'seller' ELSE 'buyer' END AS side,
               counterpart.id AS counterpart_id, counterpart.name AS counterpart_name
        FROM lab_auction_bid_deliveries AS d
        JOIN lab_auction_bid_lots AS l ON l.id = d.lot_id
        JOIN characters AS counterpart
            ON counterpart.id = CASE WHEN l.owner_id = :role_id THEN d.recipient_id ELSE l.owner_id END
        WHERE l.closed_at IS NOT NULL AND d.price > 0
          AND NOT EXISTS (SELECT 1 FROM lab_auction_event_rewards e WHERE e.lot_id = l.id)
          AND (l.owner_id = :role_id OR d.recipient_id = :role_id)
        ORDER BY l.closed_at DESC, l.id DESC
    """,
        {"role_id": role_id},
    )


def place_bid(
    database, lot_id, role_id, amount, clock, *, initial, bag=None, role_selected=True, guild_membership_24h=False
):
    """Reserve a strictly higher bid and release a replaced bidder's hold.

    An immediate transaction serializes competing bids and closures. Its time
    sample governs the same saved balance and lot that the request updates.
    Guild lots wait for their saved opening time and reject self-raises.
    Other lots charge only the increase.
    When enabled, the membership age uses that same time sample.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        role_id: Bidder's role in the synthetic profile.
        amount: New total bid.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        bag: Current catalogue used to verify an escrowed item is still offered.
        role_selected: Whether the bidder is the session's selected HTTP role.
        guild_membership_24h: Whether Guild League bids require one full day of membership.

    Returns:
        The bidder's remaining available balance.

    Raises:
        RuleError: The bidder, amount, lot, or funds fail a bid rule.
        sqlite3.Error: A required write failed.
    """
    require(positive_item_integer(amount), "invalid_auction_bid", 400)
    _require_initial_credits(initial)
    database.execute("BEGIN IMMEDIATE")
    with database:
        now = int(clock())
        advance_event_rewards(database, now)
        lot = database.execute(
            """
            SELECT l.owner_id, l.bidder_id, l.amount, d.item_id, l.guild_id,
                   EXISTS(SELECT 1 FROM lab_auction_event_rewards e WHERE e.lot_id = l.id)
            FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
            WHERE l.id = ? AND l.closed_at IS NULL AND l.opens_at <= ? AND l.expires_at > ?
        """,
            (lot_id, now, now),
        ).fetchone()
        require(lot is not None, "auction_lot_unavailable", 404)
        owner_id, previous_bidder, previous_amount, item_id, guild_id, event = lot
        if guild_id is not None:
            accepted_by = now - GUILD_LEAGUE_MEMBERSHIP_SECONDS if guild_membership_24h else None
            require(
                role_selected
                and _is_guild_member(database, guild_id, role_id, accepted_by=accepted_by)
                and (event or _is_guild_member(database, guild_id, owner_id)),
                "auction_lot_unavailable",
                404,
            )
        require(item_id is None or (bag is not None and item_id in bag.items), "auction_bid_delivery_unavailable")
        require(event or role_id != owner_id, "own_auction_lot")
        _require_role(database, role_id)
        require(amount > previous_amount, "auction_bid_too_low")
        require(guild_id is None or previous_bidder != role_id, "auction_bid_too_low")

        debit = amount - previous_amount if role_id == previous_bidder else amount
        remaining = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) - debit
        require(remaining >= 0, "auction_insufficient_funds")
        save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, remaining)
        if previous_bidder is not None and previous_bidder != role_id:
            _credit_bid_wallet(database, previous_bidder, previous_amount, initial)
        saved = database.execute(
            """
            UPDATE lab_auction_bid_lots SET bidder_id = ?, amount = ? WHERE id = ?
        """,
            (role_id, amount, lot_id),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save auction bid")
    return remaining


def event_payouts(amount, participants):
    """Split proceeds after a 10% fee rounded to the nearest credit, with ties up."""
    fee = (amount + 5) // 10
    base, extra = divmod(amount - fee, len(participants))
    winners = set(sample(participants, extra))
    return {role: base + (role in winners) for role in participants}


def close_bid_lot(
    database,
    lot_id,
    clock,
    *,
    initial,
    owner_id=None,
    viewer_id=None,
    bag=None,
    role_selected=True,
    required_guild_id=None,
    publish_delivery=None,
    guild_storage_slots=None,
):
    """Close a synthetic lot, settling delivery or releasing the hold once.

    An expired sale pays the saved event roster or the seller and delivers the
    held item. Unsold personal items return to the seller. Event rewards
    follow their saved guild and public auction schedule. Legacy
    lots refund the held credits on every eligible closure. The recorded
    single unbound item remains deliverable if the catalogue drops its ID.

    Args:
        database: Synthetic profile connection outside a transaction.
        lot_id: Identifier of the bid lot.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        owner_id: Seller requesting closure before the deadline, if any.
        viewer_id: Role triggering automatic settlement when reading, if any.
        bag: Catalogue used to deliver or return an item to a backpack.
        role_selected: Whether the actor is the session's selected role.
        required_guild_id: Require current membership in this guild for a native refresh.
        guild_storage_slots: Capacity for unsold public event rewards.
        publish_delivery: Optional callback receiving the owner account, recipient role and changed
            backpack slots after the item delivery commits.
    Returns:
        Whether the lot was closed by this call.
    Raises:
        RuleError: The item cannot be delivered or the credited balance exceeds its limit.
        sqlite3.Error: A required write failed.
    """
    _require_initial_credits(initial)
    delivery = None
    database.execute("BEGIN IMMEDIATE")
    with database:
        now = int(clock())
        lot = database.execute(
            """
            SELECT l.owner_id, l.expires_at, l.bidder_id, l.amount, d.item_id, l.guild_id, d.sack_guid
            FROM lab_auction_bid_lots AS l LEFT JOIN lab_auction_bid_deliveries AS d ON d.lot_id = l.id
            WHERE l.id = ? AND l.closed_at IS NULL AND (l.expires_at <= ? OR l.owner_id = ?)
        """,
            (lot_id, now, owner_id),
        ).fetchone()
        if lot is None:
            return False
        seller, expires_at, bidder_id, amount, item_id, guild_id, sack_guid = lot
        if item_id is not None and guild_id is None and bidder_id is not None and now < expires_at:
            return False
        actor_id = owner_id if owner_id is not None else viewer_id
        if required_guild_id is not None:
            if guild_id != required_guild_id or not role_selected or not _is_guild_member(database, guild_id, actor_id):
                return False
        elif not _can_view(database, guild_id, seller, actor_id, role_selected):
            return False
        event = database.execute("SELECT 1 FROM lab_auction_event_rewards WHERE lot_id = ?", (lot_id,)).fetchone()
        if event is not None:
            if now < expires_at:
                return False
            if bidder_id is None:
                advance_event_rewards(database, now, bag=bag, guild_storage_slots=guild_storage_slots)
                return read_bid_lot(database, lot_id)["closed_at"] is not None
        sold = item_id is not None and bidder_id is not None and now >= expires_at
        if sold:
            participants = [
                row[0]
                for row in database.execute("SELECT role_id FROM lab_auction_event_shares WHERE lot_id = ?", (lot_id,))
            ]
            payouts = event_payouts(amount, participants) if participants else {seller: amount}
            if participants:
                saved = database.executemany(
                    """
                    UPDATE lab_auction_event_shares SET payout = ?
                    WHERE lot_id = ? AND role_id = ? AND payout IS NULL
                """,
                    [(share, lot_id, role) for role, share in payouts.items()],
                )
                if saved.rowcount != len(participants):
                    raise IntegrityError("Incomplete auction payout receipt")
            for role, share in payouts.items():
                if share:
                    _credit_bid_wallet(database, role, share, initial)
        elif bidder_id is not None:
            _credit_bid_wallet(database, bidder_id, amount, initial)
        if item_id is not None:
            recipient = bidder_id if sold else seller
            require(bag is not None, "auction_bid_delivery_unavailable")
            if item_id not in bag.items:
                bag = replace(bag, items=bag.items | {item_id: BagItem(max_stack=1, bound=False)})
            if sack_guid is None:
                slots = add_items(database, recipient, bag, item_id, 1, bound=False)
            else:
                slots = restore_sack(database, recipient, bag, item_id, sack_guid)
            require(slots is not None, "auction_bid_delivery_no_space")
            if publish_delivery is not None:
                (account_id,) = database.execute(
                    "SELECT account_id FROM characters WHERE id = ?", (recipient,)
                ).fetchone()
                delivery = account_id, recipient, slots
            delivered = database.execute(
                """
                UPDATE lab_auction_bid_deliveries SET recipient_id = ?, price = ?
                WHERE lot_id = ? AND recipient_id IS NULL
            """,
                (recipient, amount if sold else 0, lot_id),
            )
            if delivered.rowcount != 1:
                raise IntegrityError("Could not record completed auction bid delivery")
        saved = database.execute(
            """
            UPDATE lab_auction_bid_lots SET bidder_id = NULL, amount = 0, closed_at = ? WHERE id = ?
        """,
            (now, lot_id),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not close auction bid lot")
    if delivery is not None:
        publish_delivery(*delivery)
    return True


def _can_view(database, guild_id, owner_id, actor_id, role_selected):
    """Check whether an actor may read a lot or trigger its settlement.

    A selected seller can inspect their own hold after leaving the guild.

    Args:
        database: Connection in the transaction reading the lot.
        guild_id: Captured guild, or None for an unrestricted lot.
        owner_id: Seller who created the lot.
        actor_id: Role requesting access.
        role_selected: Whether the actor is selected in the session.

    Returns:
        Whether the current actor is allowed access.
    """
    return guild_id is None or (
        role_selected and (actor_id == owner_id or _is_guild_member(database, guild_id, actor_id))
    )


def _is_guild_member(database, guild_id, role_id, *, accepted_by=None):
    """Check current guild membership and any required acceptance deadline.

    Args:
        database: Connection in the transaction reading or changing the lot.
        guild_id: Guild captured when the lot was created.
        role_id: Role to check.
        accepted_by: Latest eligible Unix acceptance time, or None to accept any age.

    Returns:
        Whether the role currently belongs to that guild and meets the deadline.
    """
    member = membership(database, role_id)
    return (
        member is not None
        and member["id"] == guild_id
        and (accepted_by is None or member["accepted_at"] is not None and member["accepted_at"] <= accepted_by)
    )


def _require_role(database, role_id):
    """Require the supplied role to exist in the synthetic profile.

    Args:
        database: Connection holding the current write transaction.
        role_id: Role to validate.
    Raises:
        RuleError: The role does not exist.
    """
    require(
        database.execute("SELECT 1 FROM global_roles WHERE character_id = ?", (role_id,)).fetchone() is not None,
        "character_not_found",
        404,
    )


def _require_initial_credits(initial):
    """Validate the profile's starting bid credits.

    Args:
        initial: Profile credits for a role without a wallet row.
    Raises:
        RuleError: The balance is outside the laboratory credit range.
    """
    require(type(initial) is int and 0 <= initial <= MAX_BID_CREDITS, "invalid_bid_credit_balance", 400)


def _credit_bid_wallet(database, role_id, amount, initial):
    """Credit a held amount to its recipient in the caller's transaction.

    Args:
        database: Connection holding the current write transaction.
        role_id: Role receiving the refund or proceeds.
        amount: Amount held by the lot.
        initial: Profile credits for a role without a wallet row.
    Raises:
        RuleError: The credited balance would exceed its limit.
        sqlite3.Error: The wallet write failed.
    """
    available = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) + amount
    require(available <= MAX_BID_CREDITS, "wallet_balance_limit")
    save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, available)
