#!/usr/bin/env python3
"""Build a static Mall profile from saved Global JD tables."""

import argparse
import json
from pathlib import Path

from pwm.game.global_item_data import backpack_from_tables, read_selected_rows, require_rows
from pwm.game.global_mall import parse_mall


SUPPORTED_SUBTABS = {(2, 9), (3, 0), (3, 2), (5, -1)}
OFFER_FIELDS = {
    "ItemId": "item_id", "Stack": "stack", "Price": "price", "Discount": "discount",
    "SellStart": "sell_start", "SellEnd": "sell_end", "SaleStart": "sale_start", "SaleEnd": "sale_end",
}
ROW_REQUIREMENTS = {
    "IsSell": "1", "CurrencyType": "2", "NostalgiaSellRule": "-1", "SaleAnytime": "0",
    "ServerLv": "0", "SeasonType": "-1", "SeasonDay1": "-1", "SeasonDay2": "-1",
}


def build_profiles(table_dir, goods_ids, bag_slots, starting_yuanbao):
    wanted = {str(goods_id) for goods_id in goods_ids}
    columns = ("TabIndex", "SecTabIndex", *OFFER_FIELDS, *ROW_REQUIREMENTS)
    rows = read_selected_rows(table_dir, "YuanBaoShop", columns, wanted)
    require_rows("YuanBaoShop", rows, wanted)
    offers = {}
    for key, row in rows.items():
        tab = int(row["TabIndex"]), int(row["SecTabIndex"])
        if tab not in SUPPORTED_SUBTABS or any(row[field] != expected for field, expected in ROW_REQUIREMENTS.items()):
            raise ValueError(f"YuanBaoShop[{key}] is outside the static YuanBao profiles")
        offers[key] = {field: int(row[column].removeprefix("*")) for column, field in OFFER_FIELDS.items()}
    wanted_items = {str(offer["item_id"]) for offer in offers.values()}
    items = read_selected_rows(table_dir, "CommonItem", ("BindType",), wanted_items)
    require_rows("CommonItem", items, wanted_items)
    if any(row["BindType"] not in ("0", "1") for row in items.values()):
        raise ValueError("The Mall contains an unsupported CommonItem BindType")
    backpack = {"slots": bag_slots, "items": {key: {"bound": row["BindType"] == "1"} for key, row in items.items()}}
    mall = {"starting_yuanbao": starting_yuanbao, "offers": offers}
    parse_mall(mall, backpack_from_tables(table_dir, backpack))
    return {"mall": mall, "backpack_selection": backpack}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item-tables", type=Path, required=True, help="Saved Global ResData/EN/Table directory")
    parser.add_argument("--goods-id", type=int, action="append", required=True, help="Repeat to include more offers")
    parser.add_argument("--bag-slots", type=int, required=True)
    parser.add_argument("--starting-yuanbao", type=int, required=True)
    args = parser.parse_args()
    try:
        profiles = build_profiles(args.item_tables, args.goods_id, args.bag_slots, args.starting_yuanbao)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(profiles, indent=2))


if __name__ == "__main__":
    main()
