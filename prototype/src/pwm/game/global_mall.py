"""Settlement for static Global YuanBaoShop offers paid in YuanBao."""

from dataclasses import dataclass
from datetime import datetime
from time import gmtime, strftime

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, YUANBAO, Trade, configured_id, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import unsigned_arguments

MALL_BUY = 10148
SERVER_UTC_OFFSET = 8 * 60 * 60
DATE_FORMAT = "%Y%m%d%H%M%S"


def shop_date(now):
    return int(strftime(DATE_FORMAT, gmtime(now + SERVER_UTC_OFFSET)))


@dataclass(frozen=True)
class MallOffer:
    item_id: int
    stack: int
    price: int
    discount: int
    sell_start: int
    sell_end: int
    sale_start: int
    sale_end: int

    def unit_price(self, now):
        """Apply the client sell interval and the strictly interior discount interval."""
        if (self.sell_start > 0 and now < self.sell_start) or (self.sell_end > 0 and now > self.sell_end):
            return 0
        if 0 < self.sale_start < now < self.sale_end:
            return self.discount
        return self.price


@dataclass(frozen=True)
class Mall:
    starting_yuanbao: int
    offers: dict[int, MallOffer]

    def buy(self, database, role_id, bag, goods_id, count, bound_currency, quoted_cost, *, now, grant=add_items):
        """Debit YuanBao and grant the whole purchase within the caller's write transaction."""
        offer = self.offers.get(goods_id)
        if offer is None or bound_currency or not positive_item_integer(count):
            return None
        cost = offer.unit_price(shop_date(now)) * count
        if not positive_item_integer(cost) or cost != quoted_cost:
            return None
        balance = wallet_balance(database, role_id, YUANBAO, self.starting_yuanbao) - cost
        if balance < 0:
            return None
        slots = grant(database, role_id, bag, offer.item_id, offer.stack * count)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, YUANBAO, balance)
        return Trade(slots, YUANBAO, balance)


def parse_mall(config, bag):
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != {"starting_yuanbao", "offers"} or bag is None:
        raise ValueError("A local Mall requires a backpack profile, YuanBao and offers")
    balance, entries = config["starting_yuanbao"], config["offers"]
    if type(balance) is not int or not 0 <= balance <= MAX_BALANCE or not isinstance(entries, dict) or not entries:
        raise ValueError("Invalid Mall starting balance or offers")
    offers = {}
    for key, entry in entries.items():
        goods_id = configured_id(key)
        if not isinstance(entry, dict) or entry.keys() != MallOffer.__dataclass_fields__.keys():
            raise ValueError("Each Mall offer requires an item, stack size, prices and sale dates")
        offer = MallOffer(**entry)
        if (
            not all(positive_item_integer(n) for n in (offer.item_id, offer.stack, offer.price, offer.discount))
            or offer.item_id not in bag.items
        ):
            raise ValueError("Invalid Mall item, stack size or price")
        for start, end in ((offer.sell_start, offer.sell_end), (offer.sale_start, offer.sale_end)):
            for date in (start, end):
                if type(date) is not int or (date != -1 and len(str(date)) != 14):
                    raise ValueError("Mall dates must use YYYYMMDDHHMMSS or -1")
                if date != -1:
                    datetime.strptime(str(date), DATE_FORMAT)
            if start > 0 and end > 0 and start > end:
                raise ValueError("Mall date intervals must be chronological")
        offers[goods_id] = offer
    return Mall(balance, offers)


def mall_arguments(payload, *, decoded=None):
    """Validate a mall purchase as four nonnegative arguments.

    Args:
        payload: Unmasked Protobuf payload.
        decoded: Model supplied by the dispatcher.

    Returns:
        Arguments in field order, or None if the request is invalid.
    """
    return unsigned_arguments(MALL_BUY, payload, 4, decoded=decoded)
