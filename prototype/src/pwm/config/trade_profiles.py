"""Shared loading and validation of virtual trade profiles for preflight checks."""

from pwm.game.global_auction import parse_auction, validate_bid_settings
from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_currency_exchange import parse_profile
from pwm.game.global_exchange import parse_exchange
from pwm.game.global_limit_shop import parse_limit_shop
from pwm.game.global_mall import parse_mall
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_shop import GOLD_COIN, SILVER_COIN, SILVER_INGOTS, YUANBAO, parse_shop, store_balances
from pwm.game.global_token_shop import parse_token_shop
from pwm.game.system_market import parse_system_market

FULL_EXCHANGE_PAIRS = {
    (GOLD_COIN, SILVER_COIN),
    (SILVER_INGOTS, SILVER_COIN),
    (YUANBAO, SILVER_COIN),
    (YUANBAO, GOLD_COIN),
    (YUANBAO, SILVER_INGOTS),
}


def missing_currency_pairs(conversions):
    """Find the virtual exchange directions absent from a parsed profile.

    Args:
        conversions: Coin exchange settings, or None when omitted.

    Returns:
        Missing currency pairs in stable order.
    """
    rates = conversions.rates if conversions is not None else {}
    return sorted(FULL_EXCHANGE_PAIRS - rates.keys())


def parse_trade_profiles(bag, registered, options, *, economy=None):
    """Load storefront settings once with their runtime rules and entrances.

    Args:
        bag: Parsed backpack catalog for item validation.
        registered: Configured scene definitions keyed by class ID.
        options: Resolved game constructor options.
        economy: Optional world rates, commission and extra NPC shop offers.

    Returns:
        Validated storefronts keyed by the corresponding scenario option names.

    Raises:
        ValueError: A provided trade configuration or vendor is invalid.
    """
    silver_per_ingot = economy.silver_per_ingot if economy else None
    conversions = parse_profile(options.get("currency_exchange"), silver_per_ingot=silver_per_ingot)
    shop = parse_shop(options.get("shop"), bag, offers=economy.shop if economy else None)
    if shop is not None:
        shop.validate_vendor(registered)
    profiles = {
        "currency_exchange": conversions,
        "shop": shop,
        "common_limit_shop": parse_common_limit_shop(options.get("common_limit_shop"), bag),
        "limit_shop": parse_limit_shop(options.get("limit_shop"), bag),
        "mall": parse_mall(options.get("mall"), bag),
        "exchange": parse_exchange(options.get("exchange"), bag),
        "token_shop": parse_token_shop(options.get("token_shop"), bag),
        "auction": parse_auction(options.get("auction"), bag, tables=options.get("auction_tables")),
    }
    validate_bid_settings(
        options.get("test_bid_credits"),
        bool(options.get("test_guild_auction")),
        bool(options.get("test_guild_auction_membership_24h")),
    )
    profiles["system_market"] = parse_system_market(options.get("system_market"), bag)
    market = None
    if options.get("market"):
        market = parse_market_lab(
            options["market"],
            bag,
            silver_per_ingot=silver_per_ingot,
            stall_commission=economy.stall_commission if economy else None,
        )
        market.validate_entrance(registered)
    profiles["market"] = market
    return profiles


def validate_trade_balances(bag, profiles):
    """Check that independently authored storefronts share one initial wallet.

    Args:
        bag: Validated backpack catalog.
        profiles: Parsed storefronts returned by parse_trade_profiles.

    Raises:
        ValueError: Starting balances differ for the same virtual currency.
    """
    store_balances(
        bag=bag,
        **{
            name: profiles[name]
            for name in (
                "shop",
                "common_limit_shop",
                "limit_shop",
                "market",
                "mall",
                "token_shop",
                "auction",
                "exchange",
            )
        },
    )
