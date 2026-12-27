"""Synthetic auction bid holds and delivery, separate from the fixed-price auction."""

from dataclasses import replace
from random import sample

from pwm.db import auction as store
from pwm.db.auction import DEFAULT_COMMISSION_BPS, MAX_BID_CREDITS, hold_delivery, initialize_bids, settlement_lot
from pwm.db.auction import item_lot as item_lot
from pwm.db.auction import pending_deliveries as pending_deliveries
from pwm.db.auction import sale_rows as sale_rows
from pwm.db.errors import IntegrityError
from pwm.db.inventory import stored_elsewhere
from pwm.db.roles import account_for_role, role_exists
from pwm.db.transaction import has_transaction, transaction
from pwm.game.global_depot import guild_storage_eligible, store_guild_reward
from pwm.game.global_inventory import (
    MAX_BAG_GUID,
    BagItem,
    add_items,
    consume_item_stack,
    owned_bag_stack,
    positive_item_integer,
    restore_sack,
)
from pwm.game.global_mail import Mail, allocate_mail_guid, deliver
from pwm.game.global_resale import deadline as resale_deadline
from pwm.game.global_shop import MAX_BALANCE, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import DAY_SECONDS, next_world_reset
from pwm.game.local_guild import membership
from pwm.game.local_rules import require

BID_CREDIT_CURRENCY = -1
WORLD_BID_GUID_BASE = 2**52
GUILD_LEAGUE_MEMBERSHIP_SECONDS = 86_400
GUILD_LEAGUE_OPENING_SECONDS = 60


def initialize(database):
    """Initialize the bid tables and keep older lots unrestricted.

    Keep the captured guild ID after a guild dissolves so an outstanding
    hold remains settleable by the seller.

    Args:
        database: Connection used to initialize the synthetic profile.
    """
    initialize_bids(database)


def create_bid_lot(
    database,
    owner_id,
    expires_at,
    clock,
    *,
    bag=None,
    item_guid=None,
    guild_only=False,
    event_participants=None,
    publish_reservation=None,
):
    """Create a synthetic lot and optionally hold one of the owner's items.

    A new guild lot becomes bid-eligible one minute after posting. The same
    transaction samples posting time and reserves the offered item.

    Args:
        database: Account store, engine or standalone SQLite connection outside a transaction.
        owner_id: Role creating the lot.
        expires_at: Future expiration time in Unix seconds.
        clock: Callable returning Unix seconds after the write transaction begins.
        bag: Catalogue of backpack items accepted by the synthetic profile.
        item_guid: Optional unbound backpack stack from which to hold one item.
        guild_only: Whether to scope the lot to the seller's current guild.
        event_participants: Optional roster captured by the event at completion.
        publish_reservation: Optional callback receiving the seller account, role and changed
            backpack slots after the item reservation commits.
    Returns:
        The identifier of the new bid lot.
    Raises:
        RuleError: The expiry, owner, or requested item is ineligible.
        pwm.db.errors.Error: The lot could not be saved.
    """
    reservation = None
    with transaction(database, write=True) as database:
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
        lot_id = store.create_lot(database, owner_id, expires_at, guild_id, opens_at)
        if item_guid is not None:
            sack = bag.container and bag.container.native_sack_slot and stack.item_id == bag.container.item_id
            hold_delivery(database, lot_id, stack.item_id, sack_guid=stack.guid if sack else None)
            if event_participants:
                store.save_roster(database, lot_id, event_participants)
            changed = consume_item_stack(database, owner_id, slot, stack, 1)
            if publish_reservation is not None:
                reservation = account_for_role(database, owner_id), owner_id, changed
    if reservation is not None:
        publish_reservation(*reservation)
    return lot_id


def create_event_reward(
    database,
    key,
    guild_id,
    participants,
    item_id,
    bag,
    now,
    expires_at,
    *,
    exclusive,
    world_duration,
    commission_bps=None,
):
    """Record one reward with its original participants and commission.

    Args:
        database: Existing event transaction.
        key: Stable match identifier.
        guild_id: Winning guild.
        participants: Roles eligible for a share of the sale.
        item_id: Auction item.
        bag: Profile that validates delivery.
        now: Time of the match result.
        expires_at: End of the guild bidding period.
        exclusive: Restrict the item to the guild.
        world_duration: Length of the optional public auction.
        commission_bps: Fee in basis points for new lots. None retains ten percent.

    Returns:
        New lot ID or the first receipt for the same reward.

    Raises:
        RuleError: Invalid event details or conflicting retry.
        IntegrityError: A required write failed or no transaction was open.
    """
    if not has_transaction(database):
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
    previous = store.receipt(database, key)
    if previous:
        saved = store.participants(database, previous[0])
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
    lot_id = store.create_lot(
        database, roster[0], expires_at, guild_id, min(expires_at, now + GUILD_LEAGUE_OPENING_SECONDS)
    )
    hold_delivery(
        database,
        lot_id,
        item_id,
        commission_bps=DEFAULT_COMMISSION_BPS if commission_bps is None else commission_bps,
    )
    store.record_event(
        database, key, lot_id, guild_id, exclusive, world_duration, expires_at, next_world_reset(expires_at)
    )
    store.save_roster(database, lot_id, roster)
    return lot_id


def advance_event_rewards(database, now, *, bag=None, guild_storage_slots=None, guild_id=None):
    """Process unsold event rewards once using the scheduled reset, even after downtime."""
    if not has_transaction(database):
        raise IntegrityError("Event transition requires a settlement transaction")
    due = store.due_rewards(database, now, guild_id)
    for lot_id, private, owner, exclusive, duration, opens, item_id in due:
        if not exclusive:
            if private is not None:
                if now < opens:
                    continue
                store.open_to_world(database, lot_id, opens, duration)
            if now < opens + duration or bag is None or not guild_storage_eligible(bag, item_id):
                continue
            if not store_guild_reward(database, owner, item_id, guild_storage_slots):
                continue
        store.close_lot(database, lot_id, now)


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
    lot = store.lot_state(database, lot_id)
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
    with transaction(database) as database:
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
    return store.active_lots(database, guild_id, now)


def active_world_item_lots(database, now):
    """Read active non-guild item lots for the opt-in World view.

    Args:
        database: Connection that already opened a consistent read snapshot.
        now: Unix time used to exclude expired lots.

    Returns:
        A cursor over active World lots in creation order.
    """
    return store.active_lots(database, None, now)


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
    for row in store.event_sales(database, role_id):
        history.append({k: v for k, v in dict(row).items() if v is not None} | {"currency": BID_CREDIT_CURRENCY})
    return sorted(history, key=lambda row: (row["closed_at"], row["lot_id"]), reverse=True)


def place_bid(
    database,
    lot_id,
    role_id,
    amount,
    clock,
    *,
    initial,
    bag=None,
    role_selected=True,
    guild_membership_24h=False,
    expected_guild_id=None,
):
    """Reserve a strictly higher bid and release a replaced bidder's hold.

    An immediate transaction serializes competing bids and closures. Its time
    sample governs the same saved balance and lot that the request updates.
    Guild lots wait for their saved opening time and reject self-raises.
    Other lots charge only the increase.
    When enabled, the membership age uses that same time sample.

    Args:
        database: Account store, engine or standalone SQLite connection outside a transaction.
        lot_id: Identifier of the bid lot.
        role_id: Bidder's role in the synthetic profile.
        amount: New total bid.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        bag: Current catalogue used to verify an escrowed item is still offered.
        role_selected: Whether the calling HTTP or game session selected the bidder.
        guild_membership_24h: Whether Guild League bids require one full day of membership.
        expected_guild_id: Guild named by the listing, if this request requires a guild sale.

    Returns:
        The bidder's remaining available balance.

    Raises:
        RuleError: The bidder, amount, lot, or funds fail a bid rule.
        pwm.db.errors.Error: A required write failed.
    """
    require(positive_item_integer(amount), "invalid_auction_bid", 400)
    _require_initial_credits(initial)
    with transaction(database, write=True) as database:
        now = int(clock())
        advance_event_rewards(database, now)
        lot = store.current_bid(database, lot_id, now)
        require(lot is not None, "auction_lot_unavailable", 404)
        owner_id, previous_bidder, previous_amount, item_id, guild_id, event = lot
        if expected_guild_id is not None:
            require(guild_id == expected_guild_id, "auction_lot_unavailable", 404)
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
        store.replace_leader(database, lot_id, role_id, amount)
    return remaining


def event_payouts(amount, participants, *, commission_bps=DEFAULT_COMMISSION_BPS):
    """Split proceeds after charging whole credits, with ties rounded up.

    Args:
        amount: Winning bid.
        participants: Original event participants.
        commission_bps: Stored charge in hundredths of one percent.

    Returns:
        Credits for each participant, including zero-value shares.
    """
    fee = (amount * commission_bps + 5000) // 10000
    base, extra = divmod(amount - fee, len(participants))
    winners = set(sample(participants, extra))
    return {role: base + (role in winners) for role in participants}


def _deliver_item(database, recipient, bag, item_id, sack_guid, policy, now):
    """Move a held item to its recipient without replacing a physical sack."""
    if policy != "mail":
        if sack_guid is None:
            slots = add_items(database, recipient, bag, item_id, 1, bound=False)
        else:
            slots = restore_sack(database, recipient, bag, item_id, sack_guid)
        if slots is not None:
            return slots
        require(policy == "bag_or_mail", "auction_bid_delivery_no_space")
    if sack_guid is not None:
        require(
            bag.container
            and bag.container.native_sack_slot
            and bag.container.item_id == item_id
            and not stored_elsewhere(database, sack_guid),
            "auction_bid_delivery_unavailable",
        )
    letter = Mail(
        allocate_mail_guid(database), recipient, "Local auction", "Winning bid", now, item_id=item_id, quantity=1
    )
    if not deliver(database, letter, source_guid=sack_guid):
        raise IntegrityError("Could not save bid delivery letter")
    return letter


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
    receipt_only=False,
    publish_delivery=None,
    guild_storage_slots=None,
    sale_delivery="bag",
):
    """Close a synthetic lot, settling delivery or releasing the hold once.

    An expired sale pays the saved event roster or the seller and delivers the
    held item. Unsold personal items return to the seller. Event rewards
    follow their saved guild and public auction schedule. Legacy
    lots refund the held credits on every eligible closure. The recorded
    single unbound item remains deliverable if the catalogue drops its ID.

    Args:
        database: Account store, engine or standalone SQLite connection outside a transaction.
        lot_id: Identifier of the bid lot.
        clock: Callable returning Unix seconds after the write transaction begins.
        initial: Profile credits for a role without a wallet row.
        owner_id: Seller requesting closure before the deadline, if any.
        viewer_id: Role triggering automatic settlement when reading, if any.
        bag: Catalogue used to deliver or return an item to a backpack.
        role_selected: Whether the actor is the session's selected role.
        required_guild_id: Require current membership in this guild for a native refresh.
        receipt_only: Settle only a due personal delivery for the viewer.
        guild_storage_slots: Capacity for unsold public event rewards.
        publish_delivery: Optional callback receiving the owner account, recipient role and changed
            backpack slots or a letter after the item delivery commits.
        sale_delivery: Destination for winning bids. Returns still use the seller's bag.
    Returns:
        Whether the lot was closed by this call.
    Raises:
        RuleError: The item cannot be delivered or the credited balance exceeds its limit.
        pwm.db.errors.Error: A required write failed.
    """
    _require_initial_credits(initial)
    delivery = None
    with transaction(database, write=True) as database:
        now = int(clock())
        lot = settlement_lot(database, lot_id, now, owner_id)
        if lot is None:
            return False
        seller, expires_at, bidder_id, amount, item_id, guild_id, sack_guid, commission_bps = lot
        if item_id is not None and guild_id is None and bidder_id is not None and now < expires_at:
            return False
        actor_id = owner_id if owner_id is not None else viewer_id
        if required_guild_id is not None:
            if guild_id != required_guild_id or not role_selected or not _is_guild_member(database, guild_id, actor_id):
                return False
        elif receipt_only:
            if owner_id is not None or item_id is None or now < expires_at:
                return False
            if bidder_id is None and store.is_event(database, lot_id):
                return False
            if viewer_id != (bidder_id if bidder_id is not None else seller):
                return False
        elif not _can_view(database, guild_id, seller, actor_id, role_selected):
            return False
        if store.is_event(database, lot_id):
            if now < expires_at:
                return False
            if bidder_id is None:
                advance_event_rewards(database, now, bag=bag, guild_storage_slots=guild_storage_slots)
                return read_bid_lot(database, lot_id)["closed_at"] is not None
        sold = item_id is not None and bidder_id is not None and now >= expires_at
        if sold:
            participants = store.participants(database, lot_id)
            payouts = (
                event_payouts(amount, participants, commission_bps=commission_bps) if participants else {seller: amount}
            )
            if participants:
                store.record_payouts(database, lot_id, payouts)
            for role, share in payouts.items():
                if share:
                    _credit_bid_wallet(database, role, share, initial)
        elif bidder_id is not None:
            _credit_bid_wallet(database, bidder_id, amount, initial)
        if item_id is not None:
            recipient = bidder_id if sold else seller
            require(bag is not None, "auction_bid_delivery_unavailable")
            if item_id not in bag.items:
                sale_delivery = "bag"
                bag = replace(bag, items=bag.items | {item_id: BagItem(max_stack=1, bound=False)})
            delivered = _deliver_item(
                database, recipient, bag, item_id, sack_guid, sale_delivery if sold else "bag", now
            )
            if publish_delivery is not None:
                account_id = account_for_role(database, recipient)
                delivery = account_id, recipient, delivered
            store.record_delivery(database, lot_id, recipient, amount if sold else 0)
        store.close_lot(database, lot_id, now)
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
        role_exists(database, role_id),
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
        pwm.db.errors.Error: The wallet write failed.
    """
    available = wallet_balance(database, role_id, BID_CREDIT_CURRENCY, initial) + amount
    require(available <= MAX_BID_CREDITS, "wallet_balance_limit")
    save_wallet_balance(database, role_id, BID_CREDIT_CURRENCY, available)
