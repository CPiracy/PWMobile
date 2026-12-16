#!/usr/bin/env python3
"""Build daily Hero's Order and optional stone exchange profiles from saved Global JD tables."""

import argparse
import json
from pathlib import Path

from pwm.game.global_exchange import HERO_OFFER, STONE_OFFERS, parse_exchange
from pwm.game.global_item_data import backpack_from_tables, read_selected_rows, require_rows


ROW_REQUIREMENTS = {
    "RefreshType": "1", "Bind": "1", "DayLimit": "-1", "SrvOpenDaysLimit": "0",
    "Season": "-1", "Turn": "-1", "SellStart": "-1", "SellEnd": "-1",
    "SeasonType": "-1", "SeasonDay1": "-1", "SeasonDay2": "-1",
}


def build_profiles(table_dir, bag_slots, starting_glory_coins, day_start_hour_utc, *, include_stones=False):
    """Load selected daily offers with their tab gates and matching backpack items."""
    tabs = {str(HERO_OFFER): "1"}
    if include_stones:
        tabs.update({str(key): str(tab) for key, (tab, _, _) in STONE_OFFERS.items()})
    columns = ("TabIndex", "ItemId", "Cost", "LimitCount", "MaxBuyCount", "ReqLevel", "VisiableLevel", *ROW_REQUIREMENTS)
    offers = read_selected_rows(table_dir, "ExchangeShop", columns, set(tabs))
    require_rows("ExchangeShop", offers, set(tabs))
    categories = read_selected_rows(table_dir, "Exchange", ("ShowLevel",), set(tabs.values()))
    require_rows("Exchange", categories, set(tabs.values()))
    exchange = {"starting_glory_coins": starting_glory_coins, "day_start_hour_utc": day_start_hour_utc,
                "offers": {}}
    backpack = {"slots": bag_slots, "items": {}}
    for key, tab in tabs.items():
        offer = offers[key]
        if offer["TabIndex"] != tab or any(offer[field] != expected for field, expected in ROW_REQUIREMENTS.items()):
            raise ValueError(f"ExchangeShop[{key}] is outside the static daily offers")
        minimum = max(17, int(categories[tab]["ShowLevel"]), int(offer["ReqLevel"]), int(offer["VisiableLevel"]))
        exchange["offers"][key] = {
            "item_id": int(offer["ItemId"]), "price": int(offer["Cost"]), "daily_limit": int(offer["LimitCount"]),
            "max_purchase": int(offer["MaxBuyCount"]), "min_level": minimum, "bound": True,
        }
        backpack["items"][offer["ItemId"]] = {"bound": True}
    parse_exchange(exchange, backpack_from_tables(table_dir, backpack))
    return {"exchange": exchange, "backpack_selection": backpack}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item-tables", type=Path, required=True, help="Saved Global ResData/EN/Table directory")
    parser.add_argument("--bag-slots", type=int, required=True)
    parser.add_argument("--starting-glory-coins", type=int, required=True)
    parser.add_argument("--day-start-hour-utc", type=int, required=True, help="Hour of the local world's daily reset")
    parser.add_argument("--include-stones", action="store_true", help="Include Honor and Bounty Order stone offers")
    args = parser.parse_args()
    try:
        profiles = build_profiles(args.item_tables, args.bag_slots, args.starting_glory_coins, args.day_start_hour_utc,
                                  include_stones=args.include_stones)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(profiles, indent=2))


if __name__ == "__main__":
    main()
