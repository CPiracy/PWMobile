"""Generate an optional rotating Pavilion profile from selected catalog rows."""

import argparse
import json
from pathlib import Path
from typing import Literal

from pwm.config.base import Model, read_json_profile
from pwm.config.profile_fields import Count, Id, IdKey, IndexKey
from pwm.config.trade import ShopRotation
from pwm.game.global_common_limit_shop import (
    PAVILION_SHOP_TYPE,
    parse_common_limit_shop,
)
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_shop import SILVER_COIN, ZHENBAO_COIN, parse_shop


class ReservePolicy(Model):
    """Operator settings retained across changes to the selected catalog."""

    scope: Literal["missing", "all"] = "missing"
    disabled_items: list[Id] = []
    rotation: ShopRotation
    base_price: Id
    per_level: Count
    per_class: dict[IndexKey, Id]
    prices: dict[IdKey, Id]
    currencies: dict[IdKey, Count] = {}
    currency_rates: dict[IndexKey, Id]
    limit: Id
    min_level: Id


def build_reserve(rows, bag, vendor, policy, *, pricing=None):
    """Price selected items in silver, respecting their redemption value.

    Args:
        rows: Catalog entries with combined acquisition results.
        bag: Backpack loaded with the selected item tables.
        vendor: Regular merchant with the active resale terms.
        policy: Prices, exchange rates, level requirement, limit and rotation.
        pricing: Optional output mapping for the per-item price breakdown.

    Returns:
        A server profile keyed by stable item IDs as goods indices.

    Raises:
        ValueError: A price, item or currency is ambiguous or invalid.
    """
    policy = ReservePolicy.model_validate(policy)
    disabled = set(policy.disabled_items)
    offers = {}
    rates = policy.currency_rates
    if rates.get(str(SILVER_COIN)) != 1:
        raise ValueError("Invalid silver conversion rates")
    for tender in set(policy.currencies.values()):
        if tender not in (SILVER_COIN, ZHENBAO_COIN) or str(tender) not in rates:
            raise ValueError(f"Unsupported or unpriced reserve currency {tender}")
    for row in rows:
        status = row["availability"]["status"]
        if status == "excluded" or (policy.scope == "missing" and status == "reachable"):
            continue
        item = row["item_id"]
        if item in disabled:
            continue
        key = str(item)
        if status not in ("reachable", "missing", "unreviewed") or key in offers or item not in bag.items:
            raise ValueError(f"Invalid reserve candidate {item}")
        class_key = str(row["class_id"])
        if key in policy.prices:
            source, increment, price = "manual", 0, policy.prices[key]
        else:
            source = "class" if class_key in policy.per_class else "base"
            increment = policy.per_level * max(0, row["min_level"])
            price = policy.per_class.get(class_key, policy.base_price) + increment
        if not positive_item_integer(price):
            raise ValueError(f"Invalid price for {item}")
        requested = price
        floors = {}
        for reason, credit in (("wallet_credit", bag.items[item].wallet_credit), ("resale", vendor.resale.get(item))):
            if credit and credit[1] > 0:
                currency, value = credit
                if str(currency) not in rates:
                    raise ValueError(f"Missing currency rate for {currency} on item {item}")
                rate = rates[str(currency)]
                floors[reason] = {"currency": currency, "amount": value, "rate": rate, "silver": value * rate}
                price = max(price, value * rate)
        if not positive_item_integer(price):
            raise ValueError(f"Price out of range for {item}")
        tender = policy.currencies.get(key, SILVER_COIN)
        rate = rates[str(tender)]
        units = (price + rate - 1) // rate
        if pricing is not None:
            pricing[key] = {
                "source": source,
                "level_increment": increment,
                "requested": requested,
                "floors": floors,
                "raised_by": [name for name, floor in floors.items() if floor["silver"] == price > requested],
                "silver": price,
                "currency": tender,
                "rate": rate,
                "price": units,
            }
        offers[key] = {
            "shop_type": PAVILION_SHOP_TYPE,
            "tab_type": 1,
            "item_id": item,
            "price": units,
            "limit": policy.limit,
            "expires_at": -1,
            "min_level": policy.min_level,
            "currency": tender,
        }
    profile = {"offers": offers, "rotation": policy.rotation.model_dump(), "starting_silver": 0}
    if any(offer["currency"] == ZHENBAO_COIN for offer in offers.values()):
        profile["starting_zhenbao_coin"] = 0
    return profile


def main():
    """Write expanded bag selection and merchant data outside the source tree."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "bag", "shop", "policy", "tables", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    rows = read_json_profile(args.catalog, encoding="utf-8-sig")["items"]
    selection = read_json_profile(args.bag, encoding="utf-8-sig")
    for row in rows:
        if row["availability"]["status"] != "excluded":
            selection["items"].setdefault(str(row["item_id"]), {"bound": True})
    bag = backpack_from_tables(args.tables, selection)
    vendor = parse_shop(read_json_profile(args.shop, encoding="utf-8-sig"), bag)
    policy = read_json_profile(args.policy, encoding="utf-8-sig")
    pricing = {}
    profile = build_reserve(rows, bag, vendor, policy, pricing=pricing)
    parse_common_limit_shop(profile, bag)
    args.output.mkdir()
    for name, data in (("bag", selection), ("reserve", profile), ("policy", policy), ("pricing", pricing)):
        with (args.output / f"{name}.json").open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")


if __name__ == "__main__":
    main()
