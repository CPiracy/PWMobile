"""Atomic inventory and wallet changes for an authored local NPC shop."""

from dataclasses import dataclass
from math import dist

from global_inventory import BACKPACK, add_items, positive_item_integer
from global_wire import scalar_fields


SHOP_BUY = 12131
SHOP_SELL = 11596
MAX_BALANCE = 2**63 - 1
MAX_PURCHASE_QUANTITY = 999
WALLET_FIELDS = (10, 11, 12, 13, 51, 143)
SILVER_COIN = 0
GED_COIN = 5
CURRENCY_BALANCE_LIMITS = {GED_COIN: 2**31 - 1}
CURRENCY_IDS = {str(currency) for currency in range(len(WALLET_FIELDS))}
OFFER_INDICES = {str(index) for index in range(80)}
WALLET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_wallet (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        currency_type INTEGER NOT NULL,
        balance INTEGER NOT NULL CHECK (balance >= 0),
        PRIMARY KEY (character_id, currency_type)
    )
"""


def initialize_wallet(database, starting_balances):
    database.execute(WALLET_SCHEMA)
    if GED_COIN in starting_balances and database.execute("""
        SELECT 1 FROM global_wallet WHERE currency_type = ? AND balance > ? LIMIT 1
    """, (GED_COIN, CURRENCY_BALANCE_LIMITS[GED_COIN])).fetchone():
        raise ValueError("Stored GEDCoin balance exceeds the client field range")


def wallet_balance(database, role_id, currency, default):
    row = database.execute("""
        SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = ?
    """, (role_id, currency)).fetchone()
    return row[0] if row is not None else default


def save_wallet_balance(database, role_id, currency, balance):
    database.execute("""
        INSERT INTO global_wallet (character_id, currency_type, balance) VALUES (?, ?, ?)
        ON CONFLICT (character_id, currency_type) DO UPDATE SET balance = excluded.balance
    """, (role_id, currency, balance))


@dataclass(frozen=True)
class Offer:
    item_id: int
    buy_currency: int
    buy_price: int
    sell_currency: int
    sell_price: int


@dataclass(frozen=True)
class Shop:
    shop_id: int
    scene_class: int
    npc_data_id: int
    radius: float
    starting_balances: dict[int, int]
    offers: dict[int, Offer]

    def nearby(self, scene, position):
        return scene.class_id == self.scene_class and any(
            npc.data_id == self.npc_data_id and dist(npc.position, position) <= self.radius for npc in scene.npcs
        )

    def buy(self, database, role_id, bag, shop_id, offer_index, count):
        """Debit the wallet and grant the whole purchase within the caller's transaction."""
        offer = self.offers.get(offer_index)
        if shop_id != self.shop_id or offer is None or not 1 <= count <= MAX_PURCHASE_QUANTITY:
            return None
        currency = offer.buy_currency
        balance = wallet_balance(database, role_id, currency, self.starting_balances[currency])
        balance -= offer.buy_price * count
        if balance < 0:
            return None
        slots = add_items(database, role_id, bag, offer.item_id, count)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, currency, balance)
        return slots, currency, balance

    def sell(self, database, role_id, pack, guid):
        """Sell a whole owned backpack stack within the caller's transaction."""
        if pack != BACKPACK or not 0 < guid <= MAX_BALANCE:
            return None
        row = database.execute("""
            SELECT slot, item_id, quantity FROM global_bag WHERE character_id = ? AND guid = ?
        """, (role_id, guid)).fetchone()
        if row is None:
            return None
        slot, item_id, quantity = row
        offer = next((offer for offer in self.offers.values() if offer.item_id == item_id), None)
        if offer is None or not offer.sell_price:
            return None
        currency = offer.sell_currency
        balance = wallet_balance(database, role_id, currency, self.starting_balances[currency])
        balance += offer.sell_price * quantity
        if balance > CURRENCY_BALANCE_LIMITS.get(currency, MAX_BALANCE):
            return None
        database.execute("DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (role_id, guid))
        save_wallet_balance(database, role_id, currency, balance)
        return {slot: None}, currency, balance


def parse_shop(config, bag):
    if config is None:
        return None
    required = {"shop_id", "scene_class", "npc_data_id", "radius", "starting_balances", "offers"}
    if not isinstance(config, dict) or config.keys() != required or bag is None:
        raise ValueError("A local shop requires a backpack profile, one vendor, a wallet and offers")
    if not all(positive_item_integer(config[field]) for field in ("shop_id", "scene_class", "npc_data_id")):
        raise ValueError("Invalid local shop, scene or NPC ID")
    if type(config["radius"]) not in (int, float) or not 0 < config["radius"] <= 1e7:
        raise ValueError("Invalid shop radius")
    balances = config["starting_balances"]
    if not isinstance(balances, dict) or not balances or any(
        currency not in CURRENCY_IDS or type(balance) is not int
        or not 0 <= balance <= CURRENCY_BALANCE_LIMITS.get(int(currency), MAX_BALANCE)
        for currency, balance in balances.items()
    ):
        raise ValueError("Invalid shop currencies or initial balances")
    balances = {int(currency): balance for currency, balance in balances.items()}
    if not isinstance(config["offers"], dict) or not config["offers"]:
        raise ValueError("Shop offers must be a nonempty object keyed by offer index")
    offers, item_ids = {}, set()
    for index, entry in config["offers"].items():
        if index not in OFFER_INDICES:
            raise ValueError("Invalid shop offer index")
        offer_fields = {"item_id", "buy_currency", "buy_price", "sell_currency", "sell_price"}
        if not isinstance(entry, dict) or entry.keys() != offer_fields:
            raise ValueError("Each shop offer requires an item ID, prices and currencies")
        offer = Offer(**entry)
        if (not positive_item_integer(offer.item_id) or offer.item_id not in bag.items or offer.item_id in item_ids
                or not positive_item_integer(offer.buy_price) or type(offer.sell_price) is not int
                or not 0 <= offer.sell_price < 2**31
                or any(type(currency) is not int or currency not in balances
                       for currency in (offer.buy_currency, offer.sell_currency))):
            raise ValueError("Invalid shop offer or duplicate item ID")
        offers[int(index)] = offer
        item_ids.add(offer.item_id)
    return Shop(**dict(config, starting_balances=balances, offers=offers))


def shop_arguments(message, payload):
    fields = {index: 0 for index in range(1, (4 if message == SHOP_BUY else 3))}
    try:
        values = list(scalar_fields(payload, wire_types=fields))
    except (IndexError, ValueError):
        return None
    parsed = dict(values)
    if len(values) != len(fields) or parsed.keys() != fields.keys():
        return None
    return tuple(parsed[index] for index in fields)
