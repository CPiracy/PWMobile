"""Auction listings, seller cancellations, and local fixed-price purchases."""

from dataclasses import dataclass
from heapq import merge

from pwm.db import listings
from pwm.db.errors import IntegrityError
from pwm.db.inventory import owned_stack, stored_elsewhere
from pwm.db.listings import BUYOUT_SCHEMA as BUYOUT_SCHEMA
from pwm.db.listings import SCHEMA as SCHEMA
from pwm.db.listings import initialize_auction as initialize_auction
from pwm.db.listings import owned_lots as owned_lots
from pwm.db.roles import owns_role
from pwm.game import global_resale, local_auction_bid
from pwm.game.global_inventory import (
    MAX_BAG_GUID,
    MAX_ITEM_INTEGER,
    Stack,
    consume_item_stack,
    positive_item_integer,
    restore_stack,
)
from pwm.game.global_item_data import read_selected_rows, require_rows
from pwm.game.global_mail import AUCTION_MAIL_BASE, Mail, accepts_attachment, deliver
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, YUANBAO, save_wallet_balance, wallet_balance
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, single_values
from pwm.protocol.global_wire import HEADER, MAX_FRAME
from pwm.protocol.messages import message_type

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
MISSING_INT = -1
LOT_GUID_BASE = 2**40
RETURN_MAIL_GUID_BASE = AUCTION_MAIL_BASE
DAILY_SETTLEMENT = (1200, 2000)
WORLD_REQUESTS = {SELL_INFO, SELL, ASK_SELL_LIST, ASK_HISTORY, LOOK, CANCEL, BUY}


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

    def apply_starting_balances(self, balances):
        """Add auction balances to a shared wallet without changing earlier amounts.

        Args:
            balances: Mutable currency defaults for the configured shops and market.

        Raises:
            ValueError: A previously configured balance disagrees with the auction.
        """
        if balances.setdefault(SILVER_COIN, self.starting_silver) != self.starting_silver:
            raise ValueError("World Auction requires the same starting silver as the shops and market")
        initial = self.buyout_starting_balance
        if initial is not None and balances.setdefault(YUANBAO, initial) != initial:
            raise ValueError("Auction and shop profiles disagree on the initial wallet balance")

    def quote(self, item_id):
        """Return the World Auction price limits and sale preview."""
        return command_type(SELL_QUOTE)(
            f1=item_id,
            f2=self.fee_rate,
            f4=self.step_percent,
            f5=self.base_min,
            f6=self.base_max,
            f7=self.buyout_min,
            f8=self.buyout_max,
            f9=self.max_fee,
            f10=DAILY_SETTLEMENT[0],
            f11=DAILY_SETTLEMENT[1],
            f12=self.presentation_seconds,
        ).SerializeToString()


def validate_bid_settings(credits, guild, membership_24h):
    """Validate the optional test bidding profiles before startup.

    Args:
        credits: Starting local test credits, or None to disable bidding.
        guild: Whether the test Guild Auction is enabled.
        membership_24h: Whether guild bids require one full day of membership.

    Raises:
        ValueError: A credit amount or combination of settings is invalid.
    """
    if credits is not None and (type(credits) is not int or not 0 <= credits <= local_auction_bid.MAX_BID_CREDITS):
        raise ValueError("Invalid starting credits for local test bids")
    if guild and credits is None:
        raise ValueError("The test Guild Auction requires a local bidding profile")
    if membership_24h and not guild:
        raise ValueError("The 24-hour membership rule requires the test Guild Auction")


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


def arguments(message, payload, *, decoded=None):
    """Decode World Auction requests, including the empty history request."""
    if message not in WORLD_REQUESTS:
        return None
    values = single_values(message, payload, decoded=decoded)
    if values is None:
        return None
    if message == ASK_HISTORY:
        return {} if not values else None
    if message == BUY:
        if (
            values.get(1) == WORLD_TYPE
            and LOT_GUID_BASE < values.get(2, 0) <= MAX_BAG_GUID
            and positive_item_integer(values.get(3))
            and values.get(4, 0) == 0
            and positive_item_integer(values.get(5))
        ):
            return values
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


def world_bid_arguments(payload, *, decoded=None):
    """Select a type-1 request addressed to the isolated synthetic bid range."""
    values = arguments(BUY, payload, decoded=decoded)
    if values is None or values.get(2, 0) < local_auction_bid.WORLD_BID_GUID_BASE or values.get(4, 0) != 0:
        return None
    return values


def guild_auction_request(payload, *, decoded=None):
    """Check the client request for the authored Guild War list.

    Args:
        payload: Protobuf fields for the activity and optional World favorite flag.
        decoded: Optional request model from the dispatcher.

    Returns:
        Whether the request selects the supported guild list.
    """
    values = single_values(GUILD_INFO_REQUEST, payload, decoded=decoded)
    return values is not None and values.get(1) == GUILD_WAR_ACTIVITY and values.get(2, 0) in (0, 1)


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
    reply = command_type(GUILD_INFO_RESULT)
    body = bytearray(reply(f1=GUILD_WAR_ACTIVITY).SerializeToString())
    for lot in lots:
        field = reply(f2=[guild_auction_item(lot, now)]).SerializeToString()
        if len(body) + len(field) + HEADER.size > MAX_FRAME:
            break
        body.extend(field)
    return bytes(body)


def guild_bid_arguments(payload, *, decoded=None):
    """Decode one fully specified Guild War bid request.

    Args:
        payload: Protobuf fields from the native auction bid message.
        decoded: Optional request model from the dispatcher.

    Returns:
        The validated field mapping, or None when this is not a supported bid.
    """
    values = single_values(BUY, payload, decoded=decoded)
    if (
        values
        and values.keys() == {1, 2, 3, 4, 5}
        and values[1] == 0
        and values[4] == GUILD_WAR_ACTIVITY
        and MAX_BAG_GUID < values[2] < 2**64
        and positive_item_integer(values[3])
        and positive_item_integer(values[5])
    ):
        return values
    return None


def lot_refresh(payload, *, decoded=None):
    """Decode a native row refresh within its auction's bid range.

    The auction type and row GUID must identify the same authored ledger.

    Args:
        payload: Protobuf fields sent when the displayed countdown ends.
        decoded: Optional request model from the dispatcher.

    Returns:
        An auction type and its local lot ID, or None for an unsupported row.
    """
    values = single_values(LOT_REFRESH, payload, decoded=decoded)
    if values and values.keys() == {1, 2}:
        auction_type, guid = values[1], values[2]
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
        Fields for a nested auction item.
    """
    guid = MAX_BAG_GUID + lot["id"]
    item = Stack(lot["item_id"], guid, False, 1)
    remaining = max(0, min(lot["expires_at"] - now, MAX_ITEM_INTEGER))
    entry = {
        "f1": guid,
        "f2": state,
        "f3": lot["owner_id"],
        "f4": item.item_fields(),
        "f5": remaining,
        "f6": 1,
        "f14": GUILD_WAR_ACTIVITY,
    }
    if lot["bidder_id"] is not None:
        entry.update(f8=lot["bidder_name"], f9=lot["amount"], f11=lot["bidder_id"])
    return entry


def guild_lot_update(lot, now, *, state=BIDDING_STATE):
    """Encode one Guild War row for ``GC_RES_UPDATE_AUCTION_ONE``."""
    return command_type(LOT_UPDATE)(
        f1=GUILD_WAR_ACTIVITY, f2=guild_auction_item(lot, now, state=state)
    ).SerializeToString()


def eligible_stack(database, profile, role_id, guid, now):
    """Check ownership, binding, item eligibility and the resale deadline.

    Args:
        database: Transaction owned by the calling operation.
        profile: Eligible items for this auction.
        role_id: ID of the affected character.
        guid: Unique identifier of the item instance.
        now: Current world time in seconds.

    Returns:
        The occupied slot and its full stack, or None when listing is unavailable.
    """
    row = owned_stack(database, role_id, guid)
    if row is None:
        return None
    slot, item_id, bound, quantity = row
    if item_id not in profile.items or bound or global_resale.deadline(database, guid) > now:
        return None
    return slot, Stack(item_id, guid, False, quantity)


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
    if LOT_GUID_BASE + listings.next_lot_id(database) >= local_auction_bid.WORLD_BID_GUID_BASE:
        return None
    fee = min(base * profile.fee_rate, profile.max_fee)
    silver = wallet_balance(database, role_id, SILVER_COIN, profile.starting_silver)
    if silver < fee:
        return None
    slot, stack = location
    listings.list_stack(database, role_id, stack, base, buyout, now, profile.presentation_seconds)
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
    lot = listings.cancellable(database, role_id, lot_guid - LOT_GUID_BASE, now)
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
    listings.mark_returned(database, lot["id"], now)
    return mail


def _deliver_sale(database, buyer_id, lot, now, mail_guid, bag, delivery):
    """Transfer the original stack or retain the existing deferred-mail route."""
    item_id, guid, count = lot["item_id"], lot["source_guid"], lot["quantity"]
    if bag is not None:
        require(accepts_attachment(bag, item_id, count, has_source=True), "auction_item_unavailable")
    if delivery != "mail":
        require(
            bag is not None and (delivery == "bag_or_mail" or count <= bag.items[item_id].max_stack),
            "auction_item_unavailable",
        )
        slots = restore_stack(database, buyer_id, bag, item_id, guid, count)
        if slots is not None:
            return slots
        require(not stored_elsewhere(database, guid), "auction_item_unavailable")
        require(delivery == "bag_or_mail", "auction_bag_full")
    mail = Mail(
        mail_guid,
        buyer_id,
        "Local auction",
        "Your purchase is ready to claim.",
        now,
        item_id=lot["item_id"],
        quantity=lot["quantity"],
    )
    if not deliver(database, mail, source_guid=lot["source_guid"]):
        raise IntegrityError("Could not save auction purchase letter")
    return mail


def buy_out(database, account_id, role_id, lot_guid, price, now, initial, *, item_id=None, bag=None, delivery="mail"):
    """Settle an authored fixed-price purchase or replay the buyer's receipt.

    The caller wraps the sale, both balances and the buyer's delivery in a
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
        bag: Buyer backpack profile when direct delivery is enabled.
        delivery: Mail, direct bag or overflow mail policy.

    Returns:
        The receipt, item letter or changed slots, and seller account, role and final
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
    require(owns_role(database, account_id, role_id), "character_not_found", 404)

    lot_id = lot_guid - LOT_GUID_BASE
    if item_id is not None:
        require(listings.matches_item(database, lot_id, item_id), "auction_lot_unavailable", 404)
    previous = listings.receipt(database, lot_id)
    mail_guid = RETURN_MAIL_GUID_BASE + lot_id
    delivered = None
    payout = None
    if previous is not None:
        require(previous["buyer_id"] == role_id, "auction_lot_unavailable", 404)
        require(previous["price"] == price, "auction_price_changed")
        balance = previous["balance_after"]
        if previous["delivered_to_bag"]:
            mail_guid = None
    else:
        lot = listings.offered_lot(database, lot_id, now)
        require(lot is not None, "auction_lot_unavailable", 404)
        require(lot["account_id"] != account_id, "own_auction_lot")
        require(lot["buyout_price"] == price, "auction_price_changed")
        balance = wallet_balance(database, role_id, YUANBAO, initial) - price
        require(balance >= 0, "auction_insufficient_funds")
        seller = lot["owner_id"]
        proceeds = wallet_balance(database, seller, YUANBAO, initial) + price
        require(proceeds <= MAX_BALANCE, "wallet_balance_limit")
        delivered = _deliver_sale(database, role_id, lot, now, mail_guid, bag, delivery)
        if not isinstance(delivered, Mail):
            mail_guid = None
        save_wallet_balance(database, role_id, YUANBAO, balance)
        save_wallet_balance(database, seller, YUANBAO, proceeds)
        listings.record_sale(database, lot_id, role_id, price, balance, now, delivered_to_bag=mail_guid is None)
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
        delivered,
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
    return [{field: row[field] for field in fields} for row in listings.history(database, role_id, LOT_GUID_BASE)]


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
        listings.history(database, role_id, LOT_GUID_BASE) if buyouts else (),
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
        Fields for a fixed-price lot.
    """
    item = Stack(lot["item_id"], lot["source_guid"], False, lot["quantity"])
    return {
        "f1": LOT_GUID_BASE + lot["id"],
        "f2": state,
        "f3": lot["owner_id"],
        "f4": item.item_fields(),
        "f5": max(0, lot["presented_until"] - now),
        "f6": lot["base_price"],
        "f7": lot["buyout_price"],
        "f13": YUANBAO,
    }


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
    row = {
        "f1": guid,
        "f2": state,
        "f3": lot["owner_id"],
        "f4": item.item_fields(),
        "f5": max(0, lot["expires_at"] - now),
        "f6": 1,
        "f7": 0,
        "f13": YUANBAO,
        "f14": 0,
    }
    if lot["bidder_id"] is not None:
        row.update(f8=lot["bidder_name"] or "", f9=lot["amount"], f11=lot["bidder_id"])
    return row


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
        and 0 <= item <= MAX_ITEM_INTEGER
        and 0 <= page <= MAX_ITEM_INTEGER
    )
    synthetic = tuple(
        lot for lot in world_bids or () if query_valid and bidding_view and item in (0, MISSING_INT, lot["item_id"])
    )
    page_synthetic = ()
    if query_valid:
        regular_lots = view == PRESENTED_VIEW or buyout_view
        page_offset = min(page * LOOK_PAGE_SIZE, MAX_ITEM_INTEGER)
        page_synthetic = synthetic[page_offset : page_offset + LOOK_PAGE_SIZE]
        if regular_lots:
            normal_offset = max(0, page_offset - len(synthetic))
            page_limit = LOOK_PAGE_SIZE - len(page_synthetic)
            total, lots = listings.page(database, now, item, page_limit, normal_offset)
        total += len(synthetic)
    parameters = {f"f{tag}": value for tag, value in filters.items() if tag <= 17}
    for tag, source in ((21, 20), (22, 21), (23, 23), (24, 24)):
        if source in filters:
            parameters[f"f{tag}"] = filters[source]
    response = command_type(LOOK_RESULT)(**parameters, f19=total, f20=YUANBAO)
    state = BIDDING_STATE if buyout_view else PRESENTED_STATE
    if bidding_view:
        for lot in page_synthetic:
            response.f18.add(**world_bid_lot_message(lot, now))
    for lot in lots:
        response.f18.add(**lot_message(lot, now, state=state))
    return response.SerializeToString()
