"""Riverside Market packets in Global 1.799.0."""

from google.protobuf.message_factory import GetMessageClass
from google.protobuf.unknown_fields import UnknownFieldSet

from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_shop import MAX_BALANCE
from pwm.protocol.catalog import command_type, request

OPEN_MARKET = 10974
CLOSE_MARKET = 11426
GET_MARKET = 11634
RESERVE_MARKET_ITEM = 10223
RETURN_MARKET_ITEM = 11689
BUY_MARKET_ITEM = 11762
VISIT_MARKET = 11454
MARKET_OBJECT_DATA_ID = 3789
MARKET_OBJECT_GROUP = 2**30
MARKET_INFO = 10486
MY_MARKET_INFO = 12599
MAX_MARKET_NAME_LENGTH = 14
MARKET_REQUESTS = frozenset(
    {OPEN_MARKET, CLOSE_MARKET, GET_MARKET, RESERVE_MARKET_ITEM, RETURN_MARKET_ITEM, BUY_MARKET_ITEM, VISIT_MARKET}
)

MarketInfo = command_type(MARKET_INFO)
OwnMarketInfo = command_type(MY_MARKET_INFO)
MarketLot = GetMessageClass(MarketInfo.DESCRIPTOR.fields_by_number[9].message_type)


def market_arguments(opcode, payload, *, decoded=None):
    """Validate all required fields before using their values in a transaction."""
    if opcode not in MARKET_REQUESTS:
        return None
    if decoded is None:
        decoded = request(opcode, payload)
    if decoded is None or UnknownFieldSet(decoded) or decoded.ByteSize() != len(payload):
        return None
    arguments = tuple(value for _, value in decoded.ListFields())
    if len(arguments) != len(decoded.DESCRIPTOR.fields):
        return None
    if opcode == OPEN_MARKET:
        name = arguments[0]
        if isinstance(name, str) and name.strip() and len(name.encode("utf-16-le")) // 2 <= MAX_MARKET_NAME_LENGTH:
            return (name,)
        return None
    if any(not 0 < field <= MAX_BALANCE for field in arguments):
        return None
    if opcode == VISIT_MARKET and (
        arguments[1] != MARKET_OBJECT_DATA_ID or not MARKET_OBJECT_GROUP < arguments[0] < 2**31
    ):
        return None
    if opcode == RESERVE_MARKET_ITEM and not all(map(positive_item_integer, arguments[1:])):
        return None
    if opcode == BUY_MARKET_ITEM and not all(map(positive_item_integer, (arguments[0], arguments[2]))):
        return None
    return arguments


def _lot(item_id, lot_id, quantity, unit_price, created_at):
    """Build one listed stack without serializing its enclosing market.

    Args:
        item_id: Item template being offered.
        lot_id: Unique inventory stack identifier used by the offer.
        quantity: Number of units offered.
        unit_price: Price per unit.
        created_at: Time at which the lot was listed.

    Returns:
        A populated market lot message.
    """
    return MarketLot(f1=unit_price, f2={"f1": item_id, "f2": lot_id, "f3": 0, "f4": quantity, "f5": created_at})


def market_lot_message(item_id, lot_id, quantity, unit_price, created_at):
    """Serialize a single priced stack for the stall.

    Args:
        item_id: Item template being offered.
        lot_id: Unique inventory stack identifier used by the offer.
        quantity: Number of units offered.
        unit_price: Price per unit.
        created_at: Time at which the lot was listed.

    Returns:
        Protobuf bytes describing the listing.
    """
    return _lot(item_id, lot_id, quantity, unit_price, created_at).SerializeToString()


def _offers(lots):
    """Prepare the repeated offer field without sorting the owner's listings.

    Args:
        lots: Currently listed stacks in display order.

    Returns:
        One Protobuf lot model per supplied stack.
    """
    return [_lot(lot.item_id, lot.guid, lot.quantity, lot.unit_price, lot.listed_at) for lot in lots]


def closed_market_message(owner_id):
    """Mark the owner's public stall as closed.

    Args:
        owner_id: Character who owns the stall.

    Returns:
        A market update with no visible stall identifier.
    """
    return MarketInfo(f1="", f2="", f3=owner_id, f11=-1).SerializeToString()


def public_market_message(market, owner_name, profile, scene_class, position, lots):
    """Describe a stall to visitors using its location and available lots.

    Args:
        market: Open stall record.
        owner_name: Display name of the stall owner.
        profile: Price, capacity and tax settings for the stall.
        scene_class: Scene in which the stall is located.
        position: World coordinates of the stall.
        lots: Currently listed stacks in display order.

    Returns:
        Public market information encoded for Global.
    """
    x, y, z = position
    return MarketInfo(
        f1=market.name,
        f2=owner_name,
        f3=market.owner_id,
        f4=profile.deal_tax,
        f5=profile.slots,
        f6=market.quota_max - market.quota,
        f7=market.quota_max,
        f8=False,
        f9=_offers(lots),
        f11=market.id,
        f12=scene_class,
        f13=x,
        f14=y,
        f15=z,
    ).SerializeToString()


def own_market_message(market, quota, quota_max, profile, scene_class, position, lots, *, available):
    """Report the owner's stall status, taxes and listing allowance.

    Args:
        market: Current stall record, or None when the stall is closed.
        quota: Remaining listing allowance.
        quota_max: Maximum listing allowance.
        profile: Price, capacity and tax settings for the stall.
        scene_class: Scene in which the stall is located.
        position: World coordinates of the stall.
        lots: Currently listed stacks in display order.
        available: Whether the owner can interact with the stall.

    Returns:
        Owner-specific market information encoded for Global.
    """
    x, y, z = position
    result = OwnMarketInfo(
        f1=market is not None,
        f2=market.name if market else "",
        f3=profile.deal_tax,
        f4=profile.slots,
        f5=quota_max - quota,
        f6=quota_max,
        f7=False,
        f8=available,
        f9=available,
        f10=available,
        f14=0,
        f15=0,
        f16=profile.listing_tax,
        f17=profile.deal_tax,
        f20=_offers(lots),
        f24=scene_class,
        f25=x,
        f26=y,
        f27=z,
    )
    if market is not None:
        result.f23 = market.id
    return result.SerializeToString()
