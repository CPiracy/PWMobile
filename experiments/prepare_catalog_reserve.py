"""Generate an optional rotating Pavilion profile from selected catalog rows."""

import argparse
import json
from pathlib import Path

from pwm.game.global_common_limit_shop import PAVILION_SHOP_TYPE, parse_common_limit_shop
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_shop import SILVER_COIN, parse_shop


def build_reserve(rows, bag, vendor, policy):
    """Price selected items in silver, respecting their redemption value.

    Args:
        rows: Catalog entries with combined acquisition results.
        bag: Backpack loaded with the selected item tables.
        vendor: Regular merchant with the active resale terms.
        policy: Prices, exchange rates, level requirement, limit and rotation.

    Returns:
        A server profile keyed by stable item IDs as goods indices.

    Raises:
        ValueError: A price, item or currency is ambiguous or invalid.
    """
    scope = policy.get("scope", "missing")
    if scope not in ("missing", "all"):
        raise ValueError("Invalid reserve scope")
    disabled = policy.get("disabled_items", [])
    if not isinstance(disabled, list) or not all(map(positive_item_integer, disabled)):
        raise ValueError("Invalid disabled items")
    disabled = set(disabled)
    offers = {}
    rates = policy["currency_rates"]
    if rates.get(str(SILVER_COIN)) != 1 or not all(map(positive_item_integer, rates.values())):
        raise ValueError("Invalid silver conversion rates")
    for row in rows:
        status = row["availability"]["status"]
        if status == "excluded" or (scope == "missing" and status == "reachable"):
            continue
        item = row["item_id"]
        if item in disabled:
            continue
        key = str(item)
        if status not in ("reachable", "missing", "unreviewed") or key in offers or item not in bag.items:
            raise ValueError(f"Invalid reserve candidate {item}")
        base = policy["per_class"].get(str(row["class_id"]), policy["base_price"])
        price = policy["prices"].get(key, base + policy["per_level"] * max(0, row["min_level"]))
        if not positive_item_integer(price):
            raise ValueError(f"Invalid price for {item}")
        for credit in (bag.items[item].wallet_credit, vendor.resale.get(item)):
            if credit and credit[1] > 0:
                currency, value = credit
                if str(currency) not in rates:
                    raise ValueError(f"Missing currency rate for {currency} on item {item}")
                price = max(price, value * rates[str(currency)])
        if not positive_item_integer(price):
            raise ValueError(f"Price out of range for {item}")
        offers[key] = {"shop_type": PAVILION_SHOP_TYPE, "tab_type": 1, "item_id": item,
                       "price": price, "limit": policy["limit"], "expires_at": -1,
                       "min_level": policy["min_level"], "currency": SILVER_COIN}
    return {"offers": offers, "rotation": policy["rotation"], "starting_silver": 0}


def main():
    """Write expanded bag selection and merchant data outside the source tree."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "bag", "shop", "policy", "tables", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    rows = json.loads(args.catalog.read_bytes())["items"]
    selection = json.loads(args.bag.read_bytes())
    for row in rows:
        if row["availability"]["status"] != "excluded":
            selection["items"].setdefault(str(row["item_id"]), {"bound": True})
    bag = backpack_from_tables(args.tables, selection)
    vendor = parse_shop(json.loads(args.shop.read_bytes()), bag)
    profile = build_reserve(rows, bag, vendor, json.loads(args.policy.read_bytes()))
    parse_common_limit_shop(profile, bag)
    args.output.mkdir()
    for name, data in (("bag", selection), ("reserve", profile)):
        with (args.output / f"{name}.json").open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")


if __name__ == "__main__":
    main()
