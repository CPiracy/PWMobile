"""Configuration for the isolated Riverside Market protocol lab."""

from dataclasses import dataclass

from pwm.config.trade import stall_percent
from pwm.game.global_currency_exchange import ingot_rate
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_market import GOLD_INGOTS, MarketItem, MarketProfile
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, configured_id


@dataclass(frozen=True)
class MarketLab:
    catalog: MarketProfile
    scene_class: int
    npc_data_id: int
    radius: float
    seller_quotas: dict[int, int]
    open_windows: tuple[tuple[int, int], ...]
    offset_minutes: int

    def validate_entrance(self, scenes):
        """Check that the configured market can be reached in this world.

        Args:
            scenes: Loaded scenes indexed by class ID.

        Raises:
            ValueError: The target scene or its market NPC is absent.
        """
        scene = scenes.get(self.scene_class)
        if scene is None or all(npc.data_id != self.npc_data_id for npc in scene.npcs):
            raise ValueError("Market entrance NPC is missing from the game scene")

    def is_open(self, now):
        minute = (now // 60 + self.offset_minutes) % (24 * 60)
        return any(start <= minute < end for start, end in self.open_windows)


def parse_market_lab(config, bag, *, silver_per_ingot=None, stall_commission=None):
    """Build the market catalog using the world exchange rate for listing fees.

    Args:
        config: Optional Riverside Market profile.
        bag: Item catalog used to check market inventory.
        silver_per_ingot: Optional shared Gold Ingot rate.
        stall_commission: Optional sale fraction when the profile omits deal_tax.

    Returns:
        The validated market or None for a disabled profile.

    Raises:
        ValueError: If profile fields or the exchange rate are invalid.
    """
    if stall_commission is not None:
        if not isinstance(config, dict) or "deal_tax" in config:
            raise ValueError("economy.stall_commission requires a market profile without deal_tax")
        config = {**config, "deal_tax": stall_percent(stall_commission)}
    if config is None:
        return None
    required = {
        "scene_class",
        "npc_data_id",
        "radius",
        "seller_quotas",
        "open_windows",
        "offset_minutes",
        "items",
        "slots",
        "listing_tax",
        "deal_tax",
        "starting_balances",
    }
    intervals = {"approval_delay_seconds", "resale_cooldown_seconds"}
    if not isinstance(config, dict) or config.keys() - intervals != required or bag is None:
        raise ValueError("A market profile needs a backpack catalogue, scene, sellers, hours, fees and items")
    if not all(positive_item_integer(config[field]) for field in ("scene_class", "npc_data_id")):
        raise ValueError("Invalid market scene or NPC ID")
    radius, offset = config["radius"], config["offset_minutes"]
    if type(radius) not in (int, float) or not 0 < radius <= 1e7 or type(offset) is not int or abs(offset) > 840:
        raise ValueError("Invalid market radius or time zone offset")
    windows = config["open_windows"]
    if (
        not isinstance(windows, list)
        or not windows
        or any(
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(type(value) is int for value in pair)
            or not 0 <= pair[0] < pair[1] <= 24 * 60
            for pair in windows
        )
    ):
        raise ValueError("Market hours need [start, end] minute pairs")
    quotas = config["seller_quotas"]
    if (
        not isinstance(quotas, dict)
        or not quotas
        or any(type(quota) is not int or not 0 < quota <= MAX_BALANCE for quota in quotas.values())
    ):
        raise ValueError("A market profile must specify positive quotas for admitted test sellers")
    quotas = {configured_id(role): quota for role, quota in quotas.items()}
    balances = config["starting_balances"]
    if (
        not isinstance(balances, dict)
        or not balances
        or any(
            currency not in (str(SILVER_COIN), str(GOLD_INGOTS))
            or type(amount) is not int
            or not 0 <= amount <= MAX_BALANCE
            for currency, amount in balances.items()
        )
    ):
        raise ValueError("Market starting balances must be silver or Gold Ingots")
    items = config["items"]
    if not isinstance(items, dict) or not items:
        raise ValueError("A market profile needs eligible items")
    catalog = {}
    for key, entry in items.items():
        item_id = configured_id(key)
        if (
            item_id not in bag.items
            or not isinstance(entry, dict)
            or entry.keys() != {"quota", "currency", "price_min", "price_max", "price_step"}
        ):
            raise ValueError("Invalid market item or item missing from backpack catalogue")
        item = MarketItem(**entry)
        if (
            not positive_item_integer(item.quota)
            or type(item.currency) is not int
            or item.currency != GOLD_INGOTS
            or not positive_item_integer(item.price_min)
            or not positive_item_integer(item.price_max)
            or item.price_min > item.price_max
            or type(item.price_step) is not int
            or item.price_step < -1
        ):
            raise ValueError("Invalid market item limits")
        catalog[item_id] = item
    profile = MarketProfile(
        catalog,
        config["slots"],
        config["listing_tax"],
        config["deal_tax"],
        {int(currency): amount for currency, amount in balances.items()},
        silver_per_ingot=ingot_rate(silver_per_ingot),
        bag=bag,
        **{field: config[field] for field in intervals if field in config},
    )
    return MarketLab(
        profile,
        config["scene_class"],
        config["npc_data_id"],
        radius,
        quotas,
        tuple(tuple(window) for window in windows),
        offset,
    )
