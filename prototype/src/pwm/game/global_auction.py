"""Auction listings, seller cancellations, and local fixed-price purchases."""

from dataclasses import dataclass
from heapq import merge
from sqlite3 import IntegrityError

from pwm.game import global_resale, local_auction_bid
from pwm.game.global_inventory import MAX_BAG_GUID, MAX_ITEM_INTEGER, Stack, consume_item_stack, positive_item_integer
from pwm.game.global_item_data import read_selected_rows, require_rows
from pwm.game.global_mail import AUCTION_MAIL_BASE, Mail, deliver
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, YUANBAO, save_wallet_balance, wallet_balance
from pwm.game.local_rules import require
from pwm.protocol.global_wire import HEADER, MAX_FRAME, blob, integer, scalar_fields
from pwm.protocol.messages import message_type, varint_request

AuctionBidRequest = message_type("AuctionBidRequest")
AuctionRecordRequest = message_type("AuctionRecordRequest")
AuctionRecordResponse = message_type("AuctionRecordResponse")
AuctionBuyResult = message_type("AuctionBuyResult")

SELL_INFO = 11352
SELL_QUOTE = 12799
SELL = 12061
ASK_SELL_LIST = 12164
ASK_HISTORY = 11627
HISTORY_RESULT = 12867
SELL_LIST = 12276
SYNC_QUOTA = 12530
LOOK = 11944
LOOK_RESULT = 10892
CANCEL = 10280
BUY = 12500
BUY_RESULT = 10550
GUILD_INFO_REQUEST = 11928
GUILD_INFO_RESULT = 12862
LOT_REFRESH = 11955
LOT_UPDATE = 10771
GUILD_WAR_ACTIVITY = 0
WORLD_TYPE = 1
OPEN_GUILD_AUCTION = 484
OPEN_WORLD_AUCTION = 485
BIDDING_VIEW = 3
PRESENTED_VIEW = 4
BIDDING_STATE = 1
FINISHED_STATE = 2
FAILED_STATE = 3
PRESENTED_STATE = 4
BOUGHT_RECORD = 1
SOLD_RECORD = 3
LOOK_PAGE_SIZE = 24
OWN_LIST_SIZE = 20
MISSING_INT = 2**64 - 1
LOT_GUID_BASE = 2**40
RETURN_MAIL_GUID_BASE = AUCTION_MAIL_BASE
DAILY_SETTLEMENT = (1200, 2000)
REQUEST_FIELDS = {
    SELL_INFO: {1: 0, 2: 0},
    SELL: {1: 0, 2: 0, 3: 0, 4: 0},
    ASK_SELL_LIST: {1: 0},
    ASK_HISTORY: {},
    LOOK: {field: 2 if field == 22 else 0 for field in range(1, 25)},
    CANCEL: {1: 0},
    BUY: {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
}
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_auction_lots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL REFERENCES global_roles (character_id),
        source_guid INTEGER NOT NULL,
        item_id INTEGER NOT NULL CHECK (item_id > 0),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        base_price INTEGER NOT NULL CHECK (base_price > 0),
        buyout_price INTEGER NOT NULL CHECK (buyout_price >= base_price),
        listed_at INTEGER NOT NULL,
        presented_until INTEGER NOT NULL CHECK (presented_until > listed_at),
        cancelled_at INTEGER CHECK (cancelled_at >= listed_at)
    )
"""
BUYOUT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS lab_auction_sales (
        lot_id INTEGER PRIMARY KEY REFERENCES global_auction_lots (id),
        buyer_id INTEGER NOT NULL REFERENCES global_roles (character_id),
        price INTEGER NOT NULL CHECK (price > 0),
        balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
        purchased_at INTEGER NOT NULL
    )
"""


def initialize_auction(database):
    """Prepare listings and their purchase history for repeated transfers."""
    database.execute(SCHEMA)
    database.execute(BUYOUT_SCHEMA)
    global_resale.allow_relisting(database, "global_auction_lots", "lab_auction_sales")


@dataclass(frozen=True)
class AuctionProfile:
    items: frozenset[int]
    starting_silver: int
    max_lots: int
    base_min: int
    base_max: int
    buyout_min: int
    buyout_max: int
    fee_rate: int
    max_fee: int
    step_percent: int
    presentation_seconds: int
    buyout_starting_balance: int | None = None

    def quote(self, item_id):
        """Return the World Auction price limits and sale preview."""
        return (
            integer(1, item_id)
            + integer(2, self.fee_rate)
            + integer(4, self.step_percent)
            + integer(5, self.base_min)
            + integer(6, self.base_max)
            + integer(7, self.buyout_min)
            + integer(8, self.buyout_max)
            + integer(9, self.max_fee)
            + integer(10, DAILY_SETTLEMENT[0])
            + integer(11, DAILY_SETTLEMENT[1])
            + integer(12, self.presentation_seconds)
        )


def parse_auction(config, bag, *, tables=None):
    """Validate a laboratory auction profile and select eligible items.

    Args:
        config: Listing rules with an optional starting balance for local buyout.
        bag: Backpack catalog with the eligible items.
        tables: Optional item metadata directory required by the client profile.

    Returns:
        The validated profile, or None when the auction is disabled.

    Raises:
        ValueError: A profile field or item is invalid.
    """
    if config is None:
        return None
    numeric = {
        "max_lots",
        "base_min",
        "base_max",
        "buyout_min",
        "buyout_max",
        "fee_rate",
        "max_fee",
        "step_percent",
        "presentation_seconds",
    }
    required = numeric | {"items", "starting_silver"}
    if not isinstance(config, dict) or config.keys() - {"buyout_starting_balance"} != required:
        raise ValueError("Invalid World Auction profile fields")
    if "buyout_starting_balance" in config:
        initial = config["buyout_starting_balance"]
        if type(initial) is not int or not 0 <= initial <= MAX_BALANCE:
            raise ValueError("Invalid local auction buyout balance")
    items = config["items"]
    silver = config["starting_silver"]
    sack = bag.container if bag else None
    tradable_sack = sack.item_id if sack and sack.native_sack_slot and not bag.items[sack.item_id].bound else None
    if (
        bag is None
        or not isinstance(items, list)
        or not items
        or not all(positive_item_integer(i) for i in items)
        or len(set(items)) != len(items)
        or not set(items) <= bag.items.keys()
        or any(item_id in bag.equipment and item_id != tradable_sack for item_id in items)
    ):
        raise ValueError("World Auction requires distinct eligible backpack item IDs")
    fees = {"fee_rate", "max_fee"}
    if (
        not all(positive_item_integer(config[key]) for key in numeric - fees)
        or any(type(config[key]) is not int or not 0 <= config[key] <= MAX_ITEM_INTEGER for key in fees)
        or type(silver) is not int
        or not 0 <= silver <= MAX_BALANCE
        or config["max_lots"] > OWN_LIST_SIZE
        or config["base_min"] > config["base_max"]
        or config["buyout_min"] > config["buyout_max"]
        or config["base_min"] > config["buyout_max"]
        or config["base_max"] * config["fee_rate"] > MAX_ITEM_INTEGER
        or config["step_percent"] > 100
    ):
        raise ValueError("Invalid World Auction price limits, fees, or duration")
    if tables is not None:
        selected = {str(item_id) for item_id in items}
        common = read_selected_rows(tables, "CommonItem", ("AuctionItemID",), selected)
        require_rows("CommonItem", common, selected)
        if any(int(row["AuctionItemID"]) < 1 for row in common.values()):
            raise ValueError("World Auction item has no auction route in CommonItem")
    return AuctionProfile(**(config | {"items": frozenset(items)}))


def arguments(message, payload):
    """Decode World Auction requests, including the empty history request."""
    if message == ASK_HISTORY:
        return {} if varint_request(AuctionRecordRequest, payload) is not None else None
    if message == BUY:
        request = varint_request(AuctionBidRequest, payload)
        if request is None:
            return None
        values = {field.number: value for field, value in request.ListFields()}
        if (
            request.auction_type == WORLD_TYPE
            and LOT_GUID_BASE < request.auction_guid <= MAX_BAG_GUID
            and positive_item_integer(request.bid_price)
            and request.activity_type == 0
            and positive_item_integer(request.item_id)
        ):
            return values
        return None
    try:
        fields = list(scalar_fields(payload, wire_types=REQUEST_FIELDS[message]))
        values = dict(fields)
        if message == LOOK:
            values.get(22, b"").decode("utf-8")
    except (IndexError, ValueError):
        return None
    if len(fields) != len(values):
        return None
    if message == LOOK:
        return values if values.get(2) in (BIDDING_VIEW, PRESENTED_VIEW) else None
    if message == ASK_SELL_LIST:
        return values if values.get(1, 0) == 0 else None
    guid = values.get(1, 0)
    if not 0 < guid <= MAX_BAG_GUID:
        return None
    if message == SELL and (
        not positive_item_integer(values.get(2)) or not positive_item_integer(values.get(3)) or values.get(4, 0) != 0
    ):
        return None
    return values


def world_bid_arguments(payload):
    """Select a type-1 request addressed to the isolated synthetic bid range."""
    values = arguments(BUY, payload)
    if values is None or values.get(2, 0) < local_auction_bid.WORLD_BID_GUID_BASE or values.get(4, 0) != 0:
        return None
    return values


def guild_auction_request(payload):
    """Check the client request for the authored Guild War list.

    Args:
        payload: Protobuf fields for the activity and optional World favorite flag.

    Returns:
        Whether the request selects the supported guild list.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return False
    values = dict(fields)
    return len(values) == len(fields) and values.get(1) == GUILD_WAR_ACTIVITY and values.get(2, 0) in (0, 1)


def guild_auction_message(lots, now):
    """Encode active item holds from the local guild-bid ledger.

    Give each display record an unsigned ID above the range accepted by
    backpack actions and World Auction mutations.

    Args:
        lots: Visible active item lots of the selected guild.
        now: Current time in Unix seconds.

    Returns:
        The activity and complete lot records that fit in one game frame.
    """
    body = bytearray(integer(1, GUILD_WAR_ACTIVITY))
    for lot in lots:
        field = blob(2, guild_auction_item(lot, now))
        if len(body) + len(field) + HEADER.size > MAX_FRAME:
            break
        body.extend(field)
    return bytes(body)


def guild_bid_arguments(payload):
    """Decode one fully specified Guild War bid request.

    Args:
        payload: Protobuf fields from the native auction bid message.

    Returns:
        The validated field mapping, or None when this is not a supported bid.
    """
    request = varint_request(AuctionBidRequest, payload)
    if request is None or len(request.ListFields()) != 5:
        return None
    if (
        request.auction_type == 0
        and request.activity_type == GUILD_WAR_ACTIVITY
        and MAX_BAG_GUID < request.auction_guid < 2**64
        and positive_item_integer(request.bid_price)
        and positive_item_integer(request.item_id)
    ):
        return {field.number: value for field, value in request.ListFields()}
    return None


def lot_refresh(payload):
    """Decode a native row refresh within its auction's bid range.

    The auction type and row GUID must identify the same authored ledger.

    Args:
        payload: Protobuf fields sent when the displayed countdown ends.

    Returns:
        An auction type and its local lot ID, or None for an unsupported row.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    auction_type, guid = values.get(1), values.get(2, 0)
    if len(fields) == len(values) == 2:
        if auction_type == GUILD_WAR_ACTIVITY and MAX_BAG_GUID < guid <= 2 * MAX_BAG_GUID:
            return auction_type, guid - MAX_BAG_GUID
        if auction_type == WORLD_TYPE and local_auction_bid.WORLD_BID_GUID_BASE < guid <= MAX_BAG_GUID:
            return auction_type, guid - local_auction_bid.WORLD_BID_GUID_BASE
    return None


def guild_auction_item(lot, now, *, state=BIDDING_STATE):
    """Encode one saved Guild War lot as its native auction row.

    Args:
        lot: A saved guild item lot.
        now: Unix time used to encode the remaining duration.
        state: Native auction state shown for this row.

    Returns:
        The serialized ``_AUCTIONITEM`` protobuf body.
    """
    guid = MAX_BAG_GUID + lot["id"]
    item = Stack(lot["item_id"], guid, False, 1)
    remaining = max(0, min(lot["expires_at"] - now, MAX_ITEM_INTEGER))
    entry = (
        integer(1, guid)
        + integer(2, state)
        + integer(3, lot["owner_id"])
        + blob(4, item.packet())
        + integer(5, remaining)
        + integer(6, 1)
    )
    if lot["bidder_id"] is not None:
        entry += blob(8, lot["bidder_name"].encode("utf-8")) + integer(9, lot["amount"]) + integer(11, lot["bidder_id"])
    return entry + integer(14, GUILD_WAR_ACTIVITY)


def guild_lot_update(lot, now, *, state=BIDDING_STATE):
    """Encode one Guild War row for ``GC_RES_UPDATE_AUCTION_ONE``."""
    return integer(1, GUILD_WAR_ACTIVITY) + blob(2, guild_auction_item(lot, now, state=state))


def eligible_stack(database, profile, role_id, guid, now):
    row = database.execute(
        """
        SELECT slot, item_id, bound, quantity FROM global_bag WHERE character_id = ? AND guid = ?
    """,
        (role_id, guid),
    ).fetchone()
    if (
        row is None
        or row["item_id"] not in profile.items
        or row["bound"]
        or global_resale.deadline(database, guid) > now
    ):
        return None
    return row["slot"], Stack(row["item_id"], guid, False, row["quantity"])


def owned_lots(database, role_id):
    """List a role's lots still eligible for cancellation.

    Args:
        database: SQLite connection used to read the listings.
        role_id: Seller requesting their outstanding lots.

    Returns:
        The seller's unclosed lots in listing order.
    """
    return database.execute(
        """
        SELECT * FROM global_auction_lots WHERE owner_id = ? AND cancelled_at IS NULL
          AND id NOT IN (SELECT lot_id FROM lab_auction_sales)
        ORDER BY id
    """,
        (role_id,),
    ).fetchall()


def list_stack(database, profile, role_id, guid, base, buyout, now):
    """Reserve the whole stack and charge for the listing in the caller's transaction.

    Args:
        database: SQLite connection used for the transaction.
        profile: Configured auction rules and fee.
        role_id: Character offering the stack.
        guid: Backpack stack identifier.
        base: Starting price.
        buyout: Buyout price.
        now: Listing time in Unix seconds.

    Returns:
        The changed backpack slots and balance, or None if the listing is ineligible.

    Raises:
        IntegrityError: A listing write was skipped.
    """
    location = eligible_stack(database, profile, role_id, guid, now)
    if (
        location is None
        or len(owned_lots(database, role_id)) >= profile.max_lots
        or not profile.base_min <= base <= profile.base_max
        or not max(base, profile.buyout_min) <= buyout <= profile.buyout_max
    ):
        return None
    current_id = database.execute("SELECT COALESCE(MAX(id), 0) FROM global_auction_lots").fetchone()[0]
    sequence = database.execute("""
        SELECT COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'global_auction_lots'), 0)
    """).fetchone()[0]
    if LOT_GUID_BASE + max(current_id, sequence) + 1 >= local_auction_bid.WORLD_BID_GUID_BASE:
        return None
    fee = min(base * profile.fee_rate, profile.max_fee)
    silver = wallet_balance(database, role_id, SILVER_COIN, profile.starting_silver)
    if silver < fee:
        return None
    slot, stack = location
    saved = database.execute(
        """
        INSERT INTO global_auction_lots
          (owner_id, source_guid, item_id, quantity, base_price, buyout_price, listed_at, presented_until)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """,
        (role_id, guid, stack.item_id, stack.quantity, base, buyout, now, now + profile.presentation_seconds),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the auction listing")
    changed = consume_item_stack(database, role_id, slot, stack, stack.quantity)
    save_wallet_balance(database, role_id, SILVER_COIN, silver - fee)
    return changed, silver - fee


def cancel_listing(database, role_id, lot_guid, now):
    """Cancel one active owned lot and return its stack by mail.

    The caller commits both writes together. Require the cancellation to
    update the lot so a skipped write also rolls back the return letter.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Owner requesting cancellation.
        lot_guid: Public identifier of the lot.
        now: Current time in Unix seconds.

    Returns:
        The return letter, or None when the lot cannot be cancelled.

    Raises:
        IntegrityError: A return letter or cancellation write failed.
    """
    lot = database.execute(
        """
        SELECT * FROM global_auction_lots
        WHERE id = ? AND owner_id = ? AND cancelled_at IS NULL AND listed_at <= ?
          AND id NOT IN (SELECT lot_id FROM lab_auction_sales)
    """,
        (lot_guid - LOT_GUID_BASE, role_id, now),
    ).fetchone()
    if lot is None:
        return None
    return return_listing(database, lot, now, "Your cancelled listing has been returned.")


def expire_local_listings(database, role_id, now):
    """Return the expired unsold lots of the local fixed-price seller.

    The local offer ends when its display window closes. The caller
    holds the write transaction until the refreshed list is ready.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Seller requesting their outstanding listings.
        now: Current time in Unix seconds.

    Returns:
        Return letters created by this refresh, in listing order.

    Raises:
        IntegrityError: A return letter or listing closure could not be saved.
    """
    return [
        mail
        for lot in owned_lots(database, role_id)
        if lot["presented_until"] <= now
        if (mail := return_listing(database, lot, now, "Your expired listing has been returned.")) is not None
    ]


def return_listing(database, lot, now, message):
    """Close an outstanding listing and return its contents once.

    The return and closure belong to the same transaction so the
    listing cannot remain visible with a claimable return letter.

    Args:
        database: SQLite connection used for the transaction.
        lot: Outstanding auction listing owned by the seller.
        now: Time to record on the letter in Unix seconds.
        message: Text explaining the reason for the return.

    Returns:
        The saved letter, or None if the return already exists.

    Raises:
        IntegrityError: A return letter or listing closure could not be saved.
    """
    mail = Mail(
        RETURN_MAIL_GUID_BASE + lot["id"],
        lot["owner_id"],
        "World Auction",
        message,
        now,
        item_id=lot["item_id"],
        quantity=lot["quantity"],
    )
    if not deliver(database, mail, source_guid=lot["source_guid"]):
        return None
    updated = database.execute("UPDATE global_auction_lots SET cancelled_at = ? WHERE id = ?", (now, lot["id"]))
    if updated.rowcount != 1:
        raise IntegrityError("Could not close the auction listing for return")
    return mail


def buy_out(database, account_id, role_id, lot_guid, price, now, initial, *, item_id=None):
    """Settle an authored fixed-price purchase or replay the buyer's receipt.

    The caller wraps the sale, both balances and the buyer's letter in a
    single write transaction so only one buyer receives the lot.

    Args:
        database: SQLite connection in the caller's write transaction.
        account_id: Account in the active local session.
        role_id: Role making the purchase.
        lot_guid: Public identifier of the lot.
        price: Buyout price confirmed by the buyer.
        now: Current time in Unix seconds.
        initial: Default balance for wallets with no recorded credit or debit.
        item_id: Item shown in the native client quote, if supplied.

    Returns:
        The receipt, new item letter, and seller account, role and final
        balance. The last two values are absent when replaying a receipt.

    Raises:
        RuleError: The role, lot, quote or balance prevents the purchase.
        IntegrityError: A required sale or mail write was skipped.
    """
    require(
        type(lot_guid) is int and LOT_GUID_BASE < lot_guid <= MAX_BAG_GUID and positive_item_integer(price),
        "invalid_auction_quote",
        400,
    )
    owned = database.execute(
        """
        SELECT 1 FROM characters JOIN global_roles ON global_roles.character_id = characters.id
        WHERE characters.id = ? AND account_id = ?
    """,
        (role_id, account_id),
    ).fetchone()
    require(owned is not None, "character_not_found", 404)

    lot_id = lot_guid - LOT_GUID_BASE
    if item_id is not None:
        listing = database.execute("SELECT item_id FROM global_auction_lots WHERE id = ?", (lot_id,)).fetchone()
        require(listing is not None and listing["item_id"] == item_id, "auction_lot_unavailable", 404)
    previous = database.execute(
        """
        SELECT buyer_id, price, balance_after FROM lab_auction_sales WHERE lot_id = ?
    """,
        (lot_id,),
    ).fetchone()
    mail_guid = RETURN_MAIL_GUID_BASE + lot_id
    mail = None
    payout = None
    if previous is not None:
        require(previous["buyer_id"] == role_id, "auction_lot_unavailable", 404)
        require(previous["price"] == price, "auction_price_changed")
        balance = previous["balance_after"]
    else:
        lot = database.execute(
            """
            SELECT lots.*, characters.account_id FROM global_auction_lots AS lots
            JOIN characters ON characters.id = lots.owner_id
            WHERE lots.id = ? AND cancelled_at IS NULL AND listed_at <= ? AND presented_until > ?
        """,
            (lot_id, now, now),
        ).fetchone()
        require(lot is not None, "auction_lot_unavailable", 404)
        require(lot["account_id"] != account_id, "own_auction_lot")
        require(lot["buyout_price"] == price, "auction_price_changed")
        balance = wallet_balance(database, role_id, YUANBAO, initial) - price
        require(balance >= 0, "auction_insufficient_funds")
        seller = lot["owner_id"]
        proceeds = wallet_balance(database, seller, YUANBAO, initial) + price
        require(proceeds <= MAX_BALANCE, "wallet_balance_limit")
        save_wallet_balance(database, role_id, YUANBAO, balance)
        save_wallet_balance(database, seller, YUANBAO, proceeds)
        mail = Mail(
            mail_guid,
            role_id,
            "Local auction",
            "Your purchase is ready to claim.",
            now,
            item_id=lot["item_id"],
            quantity=lot["quantity"],
        )
        if not deliver(database, mail, source_guid=lot["source_guid"]):
            raise IntegrityError("Could not save auction purchase letter")
        sale = database.execute(
            """
            INSERT INTO lab_auction_sales (lot_id, buyer_id, price, balance_after, purchased_at)
            VALUES (?, ?, ?, ?, ?)
        """,
            (lot_id, role_id, price, balance, now),
        )
        if sale.rowcount != 1:
            raise IntegrityError("Could not save auction purchase receipt")
        payout = lot["account_id"], seller, proceeds
    return (
        {
            "lot_id": lot_guid,
            "character_id": role_id,
            "price": price,
            "currency": "yuanbao",
            "balance_after": balance,
            "mail_guid": mail_guid,
        },
        mail,
        payout,
    )


def sale_history(database, role_id):
    """Read completed local sales from the authorised role's perspective.

    Args:
        database: SQLite connection in the caller's read transaction.
        role_id: Role whose ownership has been checked.

    Returns:
        Lot contents, price, settlement time and the role's side, newest first.
    """
    fields = ("lot_id", "item_id", "quantity", "price", "currency", "purchased_at", "side")
    return [{field: row[field] for field in fields} for row in _sale_rows(database, role_id)]


def _sale_rows(database, role_id):
    return database.execute(
        """
        SELECT :lot_guid_base + lots.id AS lot_id, lots.item_id, lots.quantity,
               sales.price, 'yuanbao' AS currency, sales.purchased_at,
               CASE WHEN lots.owner_id = :role_id THEN 'seller' ELSE 'buyer' END AS side,
               counterpart.id AS counterpart_id, counterpart.name AS counterpart_name
        FROM lab_auction_sales AS sales
        JOIN global_auction_lots AS lots ON lots.id = sales.lot_id
        JOIN characters AS counterpart
            ON counterpart.id = CASE WHEN lots.owner_id = :role_id THEN sales.buyer_id ELSE lots.owner_id END
        WHERE sales.buyer_id = :role_id OR lots.owner_id = :role_id
        ORDER BY sales.purchased_at DESC, lots.id DESC
    """,
        {"lot_guid_base": LOT_GUID_BASE, "role_id": role_id},
    )


def sale_history_message(database, role_id, *, buyouts, bids):
    """Serialize the completed sales from oldest to newest for the client.

    The client reads the lists backwards. Keep the newest complete entries
    when the history exceeds the maximum size of one response.

    Args:
        database: The open SQLite connection for the world.
        role_id: The character whose history is requested.
        buyouts: Include the optional fixed-price ledger.
        bids: Include the optional World and Guild bid ledger.

    Returns:
        The encoded auction history, empty if the role has no sales.
    """
    entries = []
    remaining = MAX_FRAME - HEADER.size
    streams = (
        _sale_rows(database, role_id) if buyouts else (),
        local_auction_bid.sale_rows(database, role_id) if bids else (),
    )
    for row in merge(*streams, key=lambda row: (row["purchased_at"], row["lot_id"]), reverse=True):
        kind = SOLD_RECORD if row["side"] == "seller" else BOUGHT_RECORD
        entry = AuctionRecordResponse(
            types=[kind],
            target_guids=[row["counterpart_id"]],
            target_names=[row["counterpart_name"]],
            prices=[row["price"]],
            item_ids=[row["item_id"]],
            record_times=[row["purchased_at"]],
        ).SerializeToString()
        if len(entry) > remaining:
            break
        remaining -= len(entry)
        entries.append(entry)
    return b"".join(reversed(entries))


def lot_message(lot, now, *, state=PRESENTED_STATE):
    """Encode the current terms of the listed stack for the selected view.

    Args:
        lot: An auction row containing the reserved stack and prices.
        now: Current time in Unix seconds.
        state: State shown by the selected client view.

    Returns:
        A wire record for the lot.
    """
    item = Stack(lot["item_id"], lot["source_guid"], False, lot["quantity"])
    return (
        integer(1, LOT_GUID_BASE + lot["id"])
        + integer(2, state)
        + integer(3, lot["owner_id"])
        + blob(4, item.packet())
        + integer(5, max(0, lot["presented_until"] - now))
        + integer(6, lot["base_price"])
        + integer(7, lot["buyout_price"])
        + integer(13, YUANBAO)
    )


def world_bid_lot_message(lot, now, *, state=BIDDING_STATE):
    """Encode an opted-in synthetic bid lot as a World Auction row.

    Args:
        lot: Active lot or saved settlement from the local bid ledger.
        now: Unix time used to encode the remaining duration.
        state: Native auction state shown for this row.

    Returns:
        The encoded `_AUCTIONITEM` fields consumed by the ordinary list view.
    """
    guid = local_auction_bid.WORLD_BID_GUID_BASE + lot["id"]
    item = Stack(lot["item_id"], guid, False, 1)
    body = (
        integer(1, guid)
        + integer(2, state)
        + integer(3, lot["owner_id"])
        + blob(4, item.packet())
        + integer(5, max(0, lot["expires_at"] - now))
        + integer(6, 1)
        + integer(7, 0)
    )
    if lot["bidder_id"] is not None:
        body += (
            blob(8, (lot["bidder_name"] or "").encode("utf-8"))
            + integer(9, lot["amount"])
            + integer(11, lot["bidder_id"])
        )
    return body + integer(13, YUANBAO) + integer(14, 0)


def look_message(database, filters, now, *, fixed_price=False, world_bids=None):
    """Return matching active lots from Presentation and opted-in buyout views.

    Fixed-price profiles already allow immediate purchases within a lot's
    display window. The actionable tab must show the same price and ID as
    Presentation so a client can initiate that purchase.

    Args:
        database: SQLite connection used to read listings.
        filters: Requested view, item and pagination fields.
        now: Current time in Unix seconds.
        fixed_price: Whether this local profile accepts immediate buyouts.
        world_bids: Optional active synthetic lots enabled by the bid test profile.

    Returns:
        The encoded page, with the total number of matching lots.
    """
    lots = ()
    total = 0
    item = filters.get(12, 0)
    if item == MISSING_INT:
        item = 0
    page = filters.get(1, 0)
    view = filters[2]
    buyout_view = fixed_price and view == BIDDING_VIEW
    bidding_view = view == BIDDING_VIEW and (fixed_price or world_bids is not None)
    query_valid = (
        (view == PRESENTED_VIEW or bidding_view)
        and filters.get(4, 100) in (0, 100, MISSING_INT)
        and item <= MAX_ITEM_INTEGER
        and page <= MAX_ITEM_INTEGER
    )
    synthetic = tuple(
        lot for lot in world_bids or () if query_valid and bidding_view and item in (0, MISSING_INT, lot["item_id"])
    )
    page_synthetic = ()
    if query_valid:
        regular_lots = view == PRESENTED_VIEW or buyout_view
        matching = """
            FROM global_auction_lots
            WHERE cancelled_at IS NULL AND presented_until > ? AND (? = 0 OR item_id = ?)
              AND id NOT IN (SELECT lot_id FROM lab_auction_sales)
        """
        if regular_lots:
            (total,) = database.execute("SELECT COUNT(*) " + matching, (now, item, item)).fetchone()
        total += len(synthetic)
        page_offset = min(page * LOOK_PAGE_SIZE, MAX_ITEM_INTEGER)
        page_synthetic = synthetic[page_offset : page_offset + LOOK_PAGE_SIZE]
        normal_offset = max(0, page_offset - len(synthetic))
        page_limit = LOOK_PAGE_SIZE - len(page_synthetic)
        if regular_lots:
            lots = database.execute(
                "SELECT * " + matching + " ORDER BY id LIMIT ? OFFSET ?", (now, item, item, page_limit, normal_offset)
            ).fetchall()
    body = b"".join(integer(field, value) for field, value in filters.items() if field <= 17)
    state = BIDDING_STATE if buyout_view else PRESENTED_STATE
    if bidding_view:
        body += b"".join(blob(18, world_bid_lot_message(lot, now)) for lot in page_synthetic)
    body += b"".join(blob(18, lot_message(lot, now, state=state)) for lot in lots)
    body += integer(19, total) + integer(20, YUANBAO)
    return body + b"".join(
        integer(field, filters[request_field])
        for field, request_field in ((21, 20), (22, 21), (23, 23), (24, 24))
        if request_field in filters
    )
