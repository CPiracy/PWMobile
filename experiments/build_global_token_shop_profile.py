#!/usr/bin/env python3
"""Build a historical Token Exchange profile from saved Global JD tables."""

import argparse
import json
from pathlib import Path

from pwm.game.global_item_data import backpack_from_tables, read_selected_rows, require_rows
from pwm.game.global_token_shop import parse_token_shop


VERSION = "147"
GOODS_ID = "1"
OFFER_REQUIREMENTS = {
    "IsSell": "1", "IsSale": "-1", "LimitType": "2", "SendMail": "0",
    "SeasonType": "0", "SeasonDay1": "0", "SeasonDay2": "0",
}


def build_profiles(table_dir, bag_slots, starting_yuanbao):
    columns = ("ShopVersion", "StartTime", "EndTime", "PlayerLevelLimit", "TokenMaxCount",
               "CoinCostCurrencyType", "CoinPrice", "MaxBuyCount")
    versions = read_selected_rows(table_dir, "TokenExchangeShopVersion", columns, {VERSION})
    require_rows("TokenExchangeShopVersion", versions, {VERSION})
    version = versions[VERSION]
    if version["ShopVersion"] != VERSION or version["CoinCostCurrencyType"] != "2":
        raise ValueError(f"TokenExchangeShopVersion[{VERSION}] is outside the static YuanBao profiles")
    columns = ("ShopVersion", "SaveIndex", "ItemId", "Stack", "Price", "LimitCount", "LevelReq",
               "SellStart", "SellEnd", *OFFER_REQUIREMENTS)
    rows = read_selected_rows(table_dir, "TokenExchangeShop", columns, {str(key) for key in range(200)})
    require_rows("TokenExchangeShop", rows, {GOODS_ID})
    offer = rows[GOODS_ID]
    if (offer["ShopVersion"] != VERSION or offer["SellStart"] != version["StartTime"]
            or offer["SellEnd"] != version["EndTime"]
            or any(offer[field] != expected for field, expected in OFFER_REQUIREMENTS.items())):
        raise ValueError(f"TokenExchangeShop[{GOODS_ID}] is outside the fixed event offer")
    selection = {offer["ItemId"]}
    items = read_selected_rows(table_dir, "CommonItem", ("BindType",), selection)
    require_rows("CommonItem", items, selection)
    if items[offer["ItemId"]]["BindType"] not in ("0", "1"):
        raise ValueError("The Token Exchange item has an unsupported CommonItem BindType")
    backpack = {"slots": bag_slots, "items": {key: {"bound": row["BindType"] == "1"} for key, row in items.items()}}
    token_shop = {
        "version": int(VERSION), "start": int(version["StartTime"].removeprefix("*")),
        "end": int(version["EndTime"].removeprefix("*")), "min_level": int(version["PlayerLevelLimit"]),
        "starting_yuanbao": starting_yuanbao, "coin_price": int(version["CoinPrice"]),
        "coin_limit": int(version["MaxBuyCount"]), "token_limit": int(version["TokenMaxCount"]),
        "max_save_index": max(int(row["SaveIndex"]) for row in rows.values() if row["ShopVersion"] == VERSION),
        "offer": {"goods_id": int(GOODS_ID), "save_index": int(offer["SaveIndex"]), "item_id": int(offer["ItemId"]),
                  "stack": int(offer["Stack"]), "count_limit": int(offer["LimitCount"]),
                  "min_level": int(offer["LevelReq"]), "price": int(offer["Price"])},
    }
    parse_token_shop(token_shop, backpack_from_tables(table_dir, backpack))
    return {"token_shop": token_shop, "backpack_selection": backpack}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item-tables", type=Path, required=True, help="Saved Global ResData/EN/Table directory")
    parser.add_argument("--bag-slots", type=int, required=True)
    parser.add_argument("--starting-yuanbao", type=int, required=True)
    args = parser.parse_args()
    try:
        profiles = build_profiles(args.item_tables, args.bag_slots, args.starting_yuanbao)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(profiles, indent=2))


if __name__ == "__main__":
    main()
