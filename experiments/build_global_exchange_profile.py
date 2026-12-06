#!/usr/bin/env python3
"""Build a Hero's Order exchange profile from saved Global JD tables."""

import argparse
import json
from pathlib import Path

from global_exchange import HERO_OFFER, parse_exchange
from global_item_data import backpack_from_tables, read_selected_rows, require_rows


ROW_REQUIREMENTS = {
    "TabIndex": "1", "RefreshType": "1", "Bind": "1", "DayLimit": "-1", "SrvOpenDaysLimit": "0",
    "Season": "-1", "Turn": "-1", "SellStart": "-1", "SellEnd": "-1",
    "SeasonType": "-1", "SeasonDay1": "-1", "SeasonDay2": "-1",
}


def build_profiles(table_dir, bag_slots, starting_glory_coins, day_start_hour_utc):
    key = str(HERO_OFFER)
    wanted = {key}
    columns = ("ItemId", "Cost", "LimitCount", "MaxBuyCount", "ReqLevel", "VisiableLevel", *ROW_REQUIREMENTS)
    offers = read_selected_rows(table_dir, "ExchangeShop", columns, wanted)
    require_rows("ExchangeShop", offers, wanted)
    offer = offers[key]
    if any(offer[field] != expected for field, expected in ROW_REQUIREMENTS.items()):
        raise ValueError(f"ExchangeShop[{key}] is outside the static Hero's Order daily offer")
    categories = read_selected_rows(table_dir, "Exchange", ("ShowLevel",), {offer["TabIndex"]})
    require_rows("Exchange", categories, {offer["TabIndex"]})
    category = categories[offer["TabIndex"]]
    minimum = max(17, int(category["ShowLevel"]), int(offer["ReqLevel"]), int(offer["VisiableLevel"]))
    exchange = {
        "starting_glory_coins": starting_glory_coins, "day_start_hour_utc": day_start_hour_utc,
        "offers": {key: {"item_id": int(offer["ItemId"]), "price": int(offer["Cost"]),
                         "daily_limit": int(offer["LimitCount"]), "max_purchase": int(offer["MaxBuyCount"]),
                         "min_level": minimum, "bound": True}},
    }
    backpack = {"slots": bag_slots, "items": {offer["ItemId"]: {"bound": True}}}
    parse_exchange(exchange, backpack_from_tables(table_dir, backpack))
    return {"exchange": exchange, "backpack_selection": backpack}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item-tables", type=Path, required=True, help="Saved Global ResData/EN/Table directory")
    parser.add_argument("--bag-slots", type=int, required=True)
    parser.add_argument("--starting-glory-coins", type=int, required=True)
    parser.add_argument("--day-start-hour-utc", type=int, required=True, help="Hour of the local world's daily reset")
    args = parser.parse_args()
    try:
        profiles = build_profiles(args.item_tables, args.bag_slots, args.starting_glory_coins, args.day_start_hour_utc)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(profiles, indent=2))


if __name__ == "__main__":
    main()
