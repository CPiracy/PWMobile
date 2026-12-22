"""Independent coverage check for the configured virtual trade catalogues."""

import time
from collections import Counter

from pwm.config.trade_profiles import missing_currency_pairs, parse_trade_profiles, validate_trade_balances
from pwm.events import record
from pwm.game.global_common_limit_shop import PAVILION_SHOP_TYPE
from pwm.game.global_exchange import HERO_OFFER, STONE_OFFERS
from pwm.game.global_inventory import parse_bag
from pwm.game.global_limit_shop import ORDINARY_SHOP_TYPE, TIMED_SHOP_TYPES
from pwm.game.global_mall import shop_date


def limit_shop_coverage(config, shop, now):
    """Count ordinary and timed offers at the same instant, before role-level filtering.

    Args:
        config: Authored catalogue, including the operator switch.
        shop: Parsed runtime store, absent while disabled.
        now: World clock time in seconds.

    Returns:
        Configuration state, total stock and currently active counts.
    """
    offers = shop.offers.values() if shop is not None else ()
    active = Counter(offer.shop_type for offer in offers if offer.active_at(now))
    return {
        "state": "missing" if config is None else "disabled" if shop is None else "configured",
        "offer_count": len(config["offers"]) if config is not None else 0,
        "active_by_type": active,
        "active_offer_count": active.total(),
    }


def system_market_coverage(market):
    """Report the configured groups and page counts from the runtime catalogue.

    Args:
        market: System market or None for a profile without this catalogue.

    Returns:
        Counts by category with zero pages for an empty selection.
    """
    categories = market.categories if market is not None else {}
    return {
        "category_count": len(categories),
        "stocked_categories": sum(map(bool, categories.values())),
        "page_size": market.page_size if market is not None else None,
        "items_by_category": {name: len(items) for name, items in categories.items()},
        "pages_by_category": {name: market.page(name, 1).page_count for name in categories},
    }


def trade_catalog_gaps(scene, options, *, economy=None, now=None):
    """Report absent catalogues and independently missing virtual storefronts.

    Validate stock through the runtime parsers. A valid inactive or explicitly
    paused catalogue still supplies data. The ordinary auction remains optional
    and recorded separately from test-only bidding.

    Args:
        scene: Resolved primary scene.
        options: Game constructor options from the normal profile loader.
        economy: Optional world rates and commission settings.
        now: Time to use for the informational sale-window counts.

    Returns:
        Diagnostics for missing catalogue data and enabled paid checkout.

    Raises:
        ValueError: A configured catalogue cannot be loaded by the runtime.
    """
    now = time.time() if now is None else now
    registered = {profile.class_id: profile for profile in (scene, *options.get("extra_scenes", ()))}
    bag = parse_bag(options.get("bag"))
    trade = parse_trade_profiles(bag, registered, options, economy=economy)
    validate_trade_balances(bag, trade)
    shop = trade["shop"]
    mall = trade["mall"]
    exchange = trade["exchange"]
    token = trade["token_shop"]
    common = trade["common_limit_shop"]
    system = trade["system_market"]
    conversions = trade["currency_exchange"]
    market = trade["market"]
    auction = trade["auction"]
    credits = options.get("test_bid_credits")
    guild = bool(options.get("test_guild_auction"))

    coverage = system_market_coverage(system)
    rates = conversions.rates if conversions is not None else {}
    profiles = {
        "shop": (shop, sum(map(len, shop.catalogs.values())) if shop is not None else 0),
        "mall": (mall, len(mall.offers) if mall is not None else 0),
        "exchange": (exchange, len(exchange.offers) if exchange is not None else 0),
        "token_shop": (token, int(token is not None)),
        "common_limit_shop": (common, len(common.offers) if common is not None else 0),
        "system_market": (system, sum(coverage["items_by_category"].values())),
        "market": (market, len(market.catalog.items) if market is not None else 0),
        "currency_exchange": (conversions, len(rates)),
        "auction": (auction, len(auction.items) if auction is not None else 0),
    }
    catalogs = {
        name: {"state": "missing" if profile is None else "configured", "offer_count": count}
        for name, (profile, count) in profiles.items()
    }
    gaps = [
        f"{name}: missing catalogue"
        for name, (profile, _) in profiles.items()
        if profile is None and name in {"system_market", "market", "currency_exchange"}
    ]

    if mall is not None:
        date = shop_date(now)
        catalogs["mall"]["active_offer_count"] = sum(offer.unit_price(date) > 0 for offer in mall.offers.values())
    if token is not None:
        catalogs["token_shop"]["schedule_state"] = token.schedule_state(now)
        if not token.enabled:
            catalogs["token_shop"]["state"] = "disabled"

    catalogs["limit_shop"] = limit_shop_coverage(options.get("limit_shop"), trade["limit_shop"], now)
    components, details = storefront_gaps(options, trade)
    gaps.extend(components)
    for name, fields in details.items():
        catalogs[name].update(fields)

    catalogs["system_market"].update(coverage)
    if system is not None and not coverage["stocked_categories"]:
        catalogs["system_market"]["state"] = "empty"
        gaps.append("system_market: no stocked categories")

    missing = missing_currency_pairs(conversions)
    catalogs["currency_exchange"]["missing_pairs"] = missing
    if conversions is not None and missing:
        gaps.append(f"currency_exchange: missing currency pairs {missing}")
    catalogs["auction"].update(
        buyout_enabled=auction is not None and auction.buyout_starting_balance is not None,
        world_bid_state="disabled" if credits is None else "test_only",
        guild_state="test_only" if guild else "disabled",
    )
    checkout = {
        "catalog": bool(options.get("recharge_catalog")),
        "test_orders": options.get("test_recharges") is not None,
    }
    if checkout["catalog"]:
        gaps.append("recharge_catalog: disable paid catalogues for virtual trade acceptance")
    if checkout["test_orders"]:
        gaps.append("test_recharges: disable test checkout for virtual trade acceptance")
    record("trade_catalog_coverage", catalogs=catalogs, checkout=checkout, gaps=gaps)
    return gaps


def storefront_gaps(options, trade):
    """Check mandatory virtual storefronts independently of their opening times.

    Args:
        options: World inputs, including paused store definitions.
        trade: Parsed profiles with item and wallet references.

    Returns:
        Missing storefronts and coverage details for the trade report.
    """
    daily_config = options.get("limit_shop")
    exchange = trade["exchange"]
    gaps = []
    details = {}
    for name in ("shop", "mall", "exchange", "token_shop", "common_limit_shop", "limit_shop"):
        profile = daily_config if name == "limit_shop" else trade[name]
        if profile is None:
            gaps.append(f"{name}: missing catalogue")
    if exchange is not None:
        missing = sorted({HERO_OFFER, *STONE_OFFERS} - exchange.offers.keys())
        details["exchange"] = dict(missing_offers=missing)
        if missing:
            gaps.append(f"exchange: missing offer IDs {missing}")
    for name, configured, expected in (
        ("limit_shop", daily_config, {ORDINARY_SHOP_TYPE, *TIMED_SHOP_TYPES}),
        ("common_limit_shop", options.get("common_limit_shop"), {1, PAVILION_SHOP_TYPE}),
    ):
        if configured is None:
            continue
        types = Counter(offer["shop_type"] for offer in configured["offers"].values())
        missing = sorted(expected - types.keys())
        details[name] = dict(offers_by_type=types, missing_types=missing)
        if missing:
            gaps.append(f"{name}: missing shop types {missing}")
    return gaps, details
