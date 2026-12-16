"""Riverside Market packets in Global 1.799.0."""

from pwm.game.global_inventory import Stack, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE
from pwm.protocol.global_wire import blob, integer, real, scalar_fields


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
REQUEST_FIELDS = {
    OPEN_MARKET: {1: 2},
    CLOSE_MARKET: {},
    GET_MARKET: {1: 0},
    RESERVE_MARKET_ITEM: {1: 0, 2: 0, 3: 0},
    RETURN_MARKET_ITEM: {1: 0},
    BUY_MARKET_ITEM: {1: 0, 2: 0, 3: 0},
    VISIT_MARKET: {1: 0, 2: 0},
}


def market_arguments(opcode, payload):
    """Parse the original wire fields for a supported market request."""
    schema = REQUEST_FIELDS[opcode]
    try:
        fields = {}
        for tag, value in scalar_fields(payload, wire_types=schema):
            if tag in fields:
                return None
            fields[tag] = value
        if fields.keys() != schema.keys():
            return None
        arguments = tuple(fields[tag] for tag in schema)
        if opcode == OPEN_MARKET:
            name = arguments[0].decode("utf-8")
            if name.strip() and len(name.encode("utf-16-le")) // 2 <= MAX_MARKET_NAME_LENGTH:
                return (name,)
            return None
        if any(not 0 < field <= MAX_BALANCE for field in arguments):
            return None
        if opcode == VISIT_MARKET and (arguments[1] != MARKET_OBJECT_DATA_ID
                                       or not MARKET_OBJECT_GROUP < arguments[0] < 2**31):
            return None
        if opcode == RESERVE_MARKET_ITEM and not all(map(positive_item_integer, arguments[1:])):
            return None
        if opcode == BUY_MARKET_ITEM and not all(map(positive_item_integer, (arguments[0], arguments[2]))):
            return None
        return arguments
    except (IndexError, ValueError):
        return None


def market_lot_message(item_id, lot_id, quantity, unit_price, created_at):
    item = Stack(item_id, lot_id, False, quantity).packet() + integer(5, created_at)
    return integer(1, unit_price) + blob(2, item)


def closed_market_message(owner_id):
    return blob(1, b"") + blob(2, b"") + integer(3, owner_id) + integer(11, -1)


def public_market_message(market, owner_name, profile, scene_class, position, lots):
    return (
        blob(1, market.name.encode())
        + blob(2, owner_name.encode())
        + integer(3, market.owner_id)
        + integer(4, profile.deal_tax)
        + integer(5, profile.slots)
        + integer(6, market.quota_max - market.quota)
        + integer(7, market.quota_max)
        + integer(8, 0)
        + lot_messages(9, lots)
        + integer(11, market.id)
        + integer(12, scene_class)
        + position_fields(13, position)
    )


def own_market_message(market, quota, quota_max, profile, scene_class, position, lots, *, available):
    return (
        integer(1, market is not None)
        + blob(2, (market.name if market else "").encode())
        + integer(3, profile.deal_tax)
        + integer(4, profile.slots)
        + integer(5, quota_max - quota)
        + integer(6, quota_max)
        + integer(7, 0)
        + integer(8, available)
        + integer(9, available)
        + integer(10, available)
        + integer(14, 0)
        + integer(15, 0)
        + integer(16, profile.listing_tax)
        + integer(17, profile.deal_tax)
        + lot_messages(20, lots)
        + (integer(23, market.id) if market else b"")
        + integer(24, scene_class)
        + position_fields(25, position)
    )


def lot_messages(tag, lots):
    return b"".join(
        blob(tag, market_lot_message(lot.item_id, lot.guid, lot.quantity, lot.unit_price, lot.listed_at))
        for lot in lots
    )


def position_fields(first, position):
    return b"".join(real(first + index, coordinate) for index, coordinate in enumerate(position))
