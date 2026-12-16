"""Atomic inventory and wallet changes for an authored local NPC shop."""

from dataclasses import dataclass
from math import dist
from sqlite3 import IntegrityError

from pwm.game.global_inventory import BACKPACK, Stack, add_items, load_bag, positive_item_integer
from pwm.game.global_world_time import DAY_SECONDS, world_day, world_week_start
from pwm.protocol.messages import message_type, varint_request

SHOP_BUY = 12131
SHOP_SELL = 11596
SHOP_BUYBACK = 12393
EXCHANGE_BUY = 10668
_REQUESTS = {
    SHOP_BUY: message_type("StaticShopBuy"),
    SHOP_SELL: message_type("StaticShopSell"),
    SHOP_BUYBACK: message_type("StaticShopBuyback"),
    EXCHANGE_BUY: message_type("ExchangeBuy"),
}
BUYBACK_PACK = 2
BUYBACK_CAPACITY = 8
MAX_BALANCE = 2**63 - 1
MAX_PURCHASE_QUANTITY = 999
SILVER_COIN = 0
GOLD_COIN = 1
YUANBAO = 2
SILVER_INGOTS = 3
BOUND_INGOTS = 4
GED_COIN = 5
GLORY_COIN = 6
HONOR_COIN = 7
BOUNTY_ORDERS = 8
SOULDUST = 9
ZHENBAO_COIN = 20
WALLET_FIELDS = {
    SILVER_COIN: 10,
    GOLD_COIN: 11,
    YUANBAO: 12,
    SILVER_INGOTS: 13,
    BOUND_INGOTS: 51,
    GED_COIN: 143,
    GLORY_COIN: 49,
    HONOR_COIN: 53,
    BOUNTY_ORDERS: 80,
    SOULDUST: 85,
    ZHENBAO_COIN: 112,
}
CURRENCY_BALANCE_LIMITS = dict.fromkeys(
    (GED_COIN, GLORY_COIN, HONOR_COIN, BOUNTY_ORDERS, SOULDUST, ZHENBAO_COIN), 2**31 - 1
)
CURRENCY_IDS = {str(currency) for currency in range(GLORY_COIN + 1)}
OFFER_INDICES = {str(index) for index in range(80)}
WALLET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_wallet (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        currency_type INTEGER NOT NULL,
        balance INTEGER NOT NULL CHECK (balance >= 0),
        PRIMARY KEY (character_id, currency_type)
    )
"""
BUYBACK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_shop_buyback (
        sale_id INTEGER PRIMARY KEY,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 7),
        guid INTEGER NOT NULL UNIQUE,
        item_id INTEGER NOT NULL,
        bound INTEGER NOT NULL,
        quantity INTEGER NOT NULL,
        UNIQUE (character_id, slot)
    )
"""
DAILY_PURCHASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_shop_daily_purchases (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        shop_id INTEGER NOT NULL,
        offer_index INTEGER NOT NULL,
        utc_day INTEGER NOT NULL,
        purchased INTEGER NOT NULL CHECK (purchased > 0),
        PRIMARY KEY (character_id, shop_id, offer_index, utc_day)
    )
"""
ACCOUNT_DAILY_PURCHASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_shop_account_daily_purchases (
        account_id TEXT NOT NULL,
        shop_id INTEGER NOT NULL,
        offer_index INTEGER NOT NULL,
        utc_day INTEGER NOT NULL,
        purchased INTEGER NOT NULL CHECK (purchased > 0),
        PRIMARY KEY (account_id, shop_id, offer_index, utc_day)
    )
"""


def initialize_wallet(database, starting_balances):
    database.execute(WALLET_SCHEMA)
    for currency in starting_balances.keys() & CURRENCY_BALANCE_LIMITS.keys():
        if database.execute(
            """
            SELECT 1 FROM global_wallet WHERE currency_type = ? AND balance > ? LIMIT 1
        """,
            (currency, CURRENCY_BALANCE_LIMITS[currency]),
        ).fetchone():
            name = {
                GED_COIN: "GEDCoin",
                GLORY_COIN: "GloryCoins",
                HONOR_COIN: "HonorCoins",
                BOUNTY_ORDERS: "BountyMoney",
                SOULDUST: "ServantDust",
                ZHENBAO_COIN: "ZhenBaoCoin",
            }[currency]
            raise ValueError(f"Stored {name} balance exceeds the client field range")


def wallet_balance(database, role_id, currency, default):
    row = database.execute(
        """
        SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = ?
    """,
        (role_id, currency),
    ).fetchone()
    return row[0] if row is not None else default


def save_wallet_balance(database, role_id, currency, balance):
    """Store a balance as part of the caller's write transaction.

    Args:
        database: SQLite connection used for the transaction.
        role_id: Character whose wallet is changing.
        currency: Wallet currency type.
        balance: Balance to store after the transaction.

    Raises:
        IntegrityError: The wallet row was not written.
    """
    saved = database.execute(
        """
        INSERT INTO global_wallet (character_id, currency_type, balance) VALUES (?, ?, ?)
        ON CONFLICT (character_id, currency_type) DO UPDATE SET balance = excluded.balance
    """,
        (role_id, currency, balance),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save wallet balance")


def load_buyback(database, role_id):
    return {
        slot: Stack(item_id, guid, bool(bound), quantity)
        for slot, item_id, guid, bound, quantity in database.execute(
            """
                SELECT slot, item_id, guid, bound, quantity FROM global_shop_buyback
                WHERE character_id = ? ORDER BY sale_id
            """,
            (role_id,),
        )
    }


@dataclass(frozen=True)
class Offer:
    item_id: int
    buy_currency: int
    buy_price: int
    sell_currency: int | None = None
    sell_price: int | None = None
    min_level: int = 0
    profession: int = -1
    daily_limit: int | None = None
    daily_limit_scope: str = "role"
    quantity: int = 1
    period: str = "day"


@dataclass(frozen=True)
class Trade:
    bag_slots: dict[int, Stack | None]
    currency: int
    balance: int
    buyback_slots: dict[int, Stack | None] | None = None


@dataclass(frozen=True)
class Shop:
    shop_id: int
    scene_class: int
    npc_data_id: int
    radius: float
    starting_balances: dict[int, int]
    catalogs: dict[int, dict[int, Offer]]
    resale: dict[int, tuple[int, int]]
    buyback: bool

    def nearby(self, scene, position, *, server_id=None):
        """Check the vendor's interaction radius for the current scene position.

        Args:
            scene: Character's active scene.
            position: Character's current position in that scene.
            server_id: Exact vendor object requested by the client, when supplied.

        Returns:
            True when an eligible vendor is within interaction range.
        """
        return scene.class_id == self.scene_class and any(
            npc.data_id == self.npc_data_id
            and (server_id is None or npc.server_id == server_id)
            and dist(npc.position, position) <= self.radius
            for npc in scene.npcs
        )

    def buy(self, database, role, bag, shop_id, offer_index, count, *, account_id, clock):
        """Settle an eligible purchase within the caller's write transaction.

        The write transaction serializes purchases competing for the final
        units of a daily quota.

        Args:
            database: SQLite connection used for the transaction.
            role: Character record for the buyer.
            bag: Backpack profile for the purchased items.
            shop_id: Catalog identifier.
            offer_index: Index of the requested offer within its catalog.
            count: Number of bundles requested.
            account_id: Authenticated account that owns the buyer.
            clock: Callable returning Unix time in seconds.

        Returns:
            The changes to publish after commit, or None if the purchase is ineligible.

        Raises:
            IntegrityError: A purchase write was skipped.
        """
        offer = self.catalogs.get(shop_id, {}).get(offer_index)
        if (
            offer is None
            or not 1 <= count <= MAX_PURCHASE_QUANTITY
            or role["level"] < offer.min_level
            or offer.profession not in (-1, role["profession"])
        ):
            return None
        role_id = role["id"]
        currency = offer.buy_currency
        balance = wallet_balance(database, role_id, currency, self.starting_balances[currency])
        balance -= offer.buy_price * count
        if balance < 0:
            return None
        if offer.daily_limit is not None:
            if offer.daily_limit_scope == "account":
                table, owner_column, owner_id = "global_shop_account_daily_purchases", "account_id", account_id
            else:
                table, owner_column, owner_id = "global_shop_daily_purchases", "character_id", role_id
            now = clock()
            day = world_week_start(now, date_key=True) // DAY_SECONDS if offer.period == "week" else world_day(now)
            purchase_key = owner_id, shop_id, offer_index, day
            row = database.execute(
                f"""
                SELECT purchased FROM {table}
                WHERE {owner_column} = ? AND shop_id = ? AND offer_index = ? AND utc_day = ?
            """,
                purchase_key,
            ).fetchone()
            purchased = (row[0] if row is not None else 0) + count
            if purchased > offer.daily_limit:
                return None
        slots = add_items(database, role_id, bag, offer.item_id, count * offer.quantity)
        if slots is None:
            return None
        save_wallet_balance(database, role_id, currency, balance)
        if offer.daily_limit is not None:
            saved = database.execute(
                f"""
                INSERT INTO {table} ({owner_column}, shop_id, offer_index, utc_day, purchased)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT ({owner_column}, shop_id, offer_index, utc_day)
                DO UPDATE SET purchased = excluded.purchased
            """,
                (*purchase_key, purchased),
            )
            if saved.rowcount != 1:
                raise IntegrityError("Could not save the shop purchase count")
        return Trade(slots, currency, balance)

    def sell(self, database, role_id, pack, guid):
        """Sell a whole owned backpack stack within the caller's transaction."""
        if pack != BACKPACK or not 0 < guid <= MAX_BALANCE:
            return None
        row = database.execute(
            """
            SELECT slot, item_id, bound, quantity FROM global_bag WHERE character_id = ? AND guid = ?
        """,
            (role_id, guid),
        ).fetchone()
        if row is None:
            return None
        slot, item_id, bound, quantity = row
        currency, price = self.resale.get(item_id, (0, 0))
        if not price:
            return None
        payment = price * quantity
        balance = wallet_balance(database, role_id, currency, self.starting_balances[currency])
        balance += payment
        if balance > CURRENCY_BALANCE_LIMITS.get(currency, MAX_BALANCE):
            return None
        updates = None
        if self.buyback and positive_item_integer(payment):
            updates = self.record_sale(database, role_id, Stack(item_id, guid, bool(bound), quantity))
        removed = database.execute("DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (role_id, guid))
        if removed.rowcount != 1:
            raise IntegrityError("Could not remove the sold item")
        save_wallet_balance(database, role_id, currency, balance)
        return Trade({slot: None}, currency, balance, updates)

    @staticmethod
    def record_sale(database, role_id, stack):
        """Right-align sales without deleting items that are still redeemable.

        Move leftward rows from the beginning and rightward rows from the end
        to preserve unique slot numbers even after several repurchases.
        """
        history = load_buyback(database, role_id)
        if len(history) == BUYBACK_CAPACITY:
            oldest = history.pop(next(iter(history)))
            if database.execute("DELETE FROM global_shop_buyback WHERE guid = ?", (oldest.guid,)).rowcount != 1:
                raise IntegrityError("Could not evict the oldest sale")
        last = BUYBACK_CAPACITY - 1
        moves = list(zip(history, range(last - len(history), last), strict=True))
        shifts = [(dst, role_id, src) for src, dst in moves if dst < src]
        shifts.extend((dst, role_id, src) for src, dst in reversed(moves) if dst > src)
        moved = database.executemany(
            "UPDATE global_shop_buyback SET slot = ? WHERE character_id = ? AND slot = ?",
            shifts,
        )
        if moved.rowcount != len(shifts):
            raise IntegrityError("Could not compact the buyback history")
        inserted = database.execute(
            """
            INSERT INTO global_shop_buyback (character_id, slot, guid, item_id, bound, quantity)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (role_id, last, stack.guid, stack.item_id, stack.bound, stack.quantity),
        )
        if inserted.rowcount != 1:
            raise IntegrityError("Could not record the sold item")
        updates = dict.fromkeys(range(BUYBACK_CAPACITY))
        updates.update(enumerate(history.values(), last - len(history)))
        updates[last] = stack
        return updates

    def repurchase(self, database, role_id, bag, shop_id, guid):
        """Restore the sold stack and debit its resale value within the caller's transaction."""
        if not self.buyback or shop_id not in self.catalogs or not 0 < guid <= MAX_BALANCE:
            return None
        row = database.execute(
            """
            SELECT slot, item_id, bound, quantity FROM global_shop_buyback WHERE character_id = ? AND guid = ?
        """,
            (role_id, guid),
        ).fetchone()
        if row is None:
            return None
        buyback_slot, item_id, bound, quantity = row
        currency, unit_price = self.resale.get(item_id, (0, 0))
        price = unit_price * quantity
        item = bag.items.get(item_id)
        if item is None or quantity > item.max_stack or not positive_item_integer(price):
            return None
        balance = wallet_balance(database, role_id, currency, self.starting_balances[currency]) - price
        occupied = load_bag(database, role_id)
        slot = next((index for index in range(bag.slots) if index not in occupied), None)
        if balance < 0 or slot is None:
            return None
        inserted = database.execute(
            """
            INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity) VALUES (?, ?, ?, ?, ?, ?)
        """,
            (guid, role_id, slot, item_id, bound, quantity),
        )
        removed = database.execute(
            "DELETE FROM global_shop_buyback WHERE character_id = ? AND guid = ?", (role_id, guid)
        )
        if inserted.rowcount != 1 or removed.rowcount != 1:
            raise IntegrityError("Could not return the repurchased item")
        save_wallet_balance(database, role_id, currency, balance)
        return Trade({slot: Stack(item_id, guid, bool(bound), quantity)}, currency, balance, {buyback_slot: None})


def parse_shop(config, bag, *, offers=None):
    if config is None:
        if offers:
            raise ValueError("economy.shop requires a primary NPC shop profile")
        return None
    required = {"shop_id", "scene_class", "npc_data_id", "radius", "starting_balances", "offers"}
    if (
        not isinstance(config, dict)
        or not required <= config.keys()
        or config.keys() - required - {"catalogs", "buyback", "resale"}
        or bag is None
    ):
        raise ValueError("A local shop requires a backpack profile, one vendor, a wallet and offers")
    if not all(positive_item_integer(config[field]) for field in ("shop_id", "scene_class", "npc_data_id")):
        raise ValueError("Invalid local shop, scene or NPC ID")
    if type(config["radius"]) not in (int, float) or not 0 < config["radius"] <= 1e7:
        raise ValueError("Invalid shop radius")
    balances = config["starting_balances"]
    if (
        not isinstance(balances, dict)
        or not balances
        or any(
            currency not in CURRENCY_IDS
            or type(balance) is not int
            or not 0 <= balance <= CURRENCY_BALANCE_LIMITS.get(int(currency), MAX_BALANCE)
            for currency, balance in balances.items()
        )
    ):
        raise ValueError("Invalid shop currencies or initial balances")
    balances = {int(currency): balance for currency, balance in balances.items()}
    buyback, catalogs, resale_entries = (
        config.get("buyback", False),
        config.get("catalogs", {}),
        config.get("resale", {}),
    )
    if type(buyback) is not bool or not isinstance(catalogs, dict) or not isinstance(resale_entries, dict):
        raise ValueError("Invalid shop catalogs, resale prices or buyback setting")
    shop_id = config["shop_id"]
    if str(shop_id) in catalogs:
        raise ValueError("Duplicate primary shop in additional catalogs")
    resale = {}
    for key, entry in resale_entries.items():
        item_id = configured_id(key)
        if (
            item_id not in bag.items
            or not isinstance(entry, dict)
            or entry.keys() != {"currency", "price"}
            or not valid_resale(entry["currency"], entry["price"], balances)
        ):
            raise ValueError("Invalid shop resale item, currency or price")
        resale[item_id] = entry["currency"], entry["price"]
    parsed_catalogs = {}
    for key, entries in {str(shop_id): config["offers"], **catalogs}.items():
        catalog = configured_id(key)
        if catalog == shop_id and offers and entries == {}:
            parsed_catalogs[catalog] = {}
            continue
        parsed_catalogs[catalog] = parse_offers(entries, bag, balances)
        for offer in parsed_catalogs[catalog].values():
            price = offer.sell_currency, offer.sell_price
            if resale.setdefault(offer.item_id, price) != price:
                raise ValueError("Conflicting resale price for one item")
    if offers:
        _add_offers(parsed_catalogs[shop_id], offers, bag, balances)
    return Shop(
        shop_id,
        config["scene_class"],
        config["npc_data_id"],
        config["radius"],
        balances,
        parsed_catalogs,
        resale,
        buyback,
    )


def _add_offers(catalog, offers, bag, balances):
    """Fill unused primary vendor slots without implying any resale price."""
    items = {offer.item_id for offer in catalog.values()}
    for index, row in offers.items():
        path = f"economy.shop.{index}"
        if index in catalog or row.id in items:
            raise ValueError(f"{path} conflicts with a primary shop slot or item")
        if str(index) not in OFFER_INDICES or row.id not in bag.items or row.currency not in balances:
            raise ValueError(f"{path} has an unavailable slot, item or currency")
        if not all(positive_item_integer(n) for n in (row.price, row.quantity, row.limit or 1)):
            raise ValueError(f"{path} price, quantity or limit exceeds the shop range")
        catalog[index] = Offer(
            row.id,
            row.currency,
            row.price,
            quantity=row.quantity,
            daily_limit=row.limit,
            period=row.period or "day",
        )
        items.add(row.id)


def configured_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        number = int(value)
        if positive_item_integer(number) and str(number) == value:
            return number
    raise ValueError("Shop catalog and resale item IDs must be positive integers")


def valid_resale(currency, price, balances):
    return type(currency) is int and currency in balances and type(price) is int and 0 <= price < 2**31


def parse_offers(entries, bag, balances):
    """Validate and map catalog entries to the client's offer indices.

    Args:
        entries: Catalog mapping canonical string indices to offer settings.
        bag: Backpack profile containing the purchasable items.
        balances: Configured wallet balances by currency.

    Returns:
        The offers keyed by numeric index.

    Raises:
        ValueError: The catalog or an offer is invalid.
    """
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Shop offers must be a nonempty object keyed by offer index")
    offers, item_ids = {}, set()
    required = {"item_id", "buy_currency", "buy_price", "sell_currency", "sell_price"}
    for index, entry in entries.items():
        if index not in OFFER_INDICES:
            raise ValueError("Invalid shop offer index")
        if (
            not isinstance(entry, dict)
            or not required <= entry.keys()
            or entry.keys() - required - {"min_level", "profession", "daily_limit", "daily_limit_scope"}
        ):
            raise ValueError("Each shop offer requires an item ID, prices and currencies")
        if "daily_limit" in entry and not positive_item_integer(entry["daily_limit"]):
            raise ValueError("Shop offer daily_limit must be a positive integer")
        if "daily_limit_scope" in entry and (
            "daily_limit" not in entry or entry["daily_limit_scope"] not in ("role", "account")
        ):
            raise ValueError("Shop offer daily_limit_scope requires daily_limit and must be role or account")
        offer = Offer(**entry)
        if (
            not positive_item_integer(offer.item_id)
            or offer.item_id not in bag.items
            or offer.item_id in item_ids
            or not positive_item_integer(offer.buy_price)
            or type(offer.buy_currency) is not int
            or offer.buy_currency not in balances
            or not valid_resale(offer.sell_currency, offer.sell_price, balances)
            or type(offer.min_level) is not int
            or not 0 <= offer.min_level < 2**31
            or type(offer.profession) is not int
            or not -1 <= offer.profession < 2**31
        ):
            raise ValueError("Invalid shop offer or duplicate item ID")
        offers[int(index)] = offer
        item_ids.add(offer.item_id)
    return offers


def shop_arguments(message, payload):
    """Return all required arguments in field-number order, preserving explicit zeroes."""
    cls = _REQUESTS.get(message)
    if cls is None or (request := varint_request(cls, payload)) is None:
        return None
    values = tuple(value for _, value in request.ListFields())
    if len(values) != len(cls.DESCRIPTOR.fields) or any(value < 0 for value in values):
        return None
    return values
