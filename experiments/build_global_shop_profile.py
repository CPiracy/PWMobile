#!/usr/bin/env python3
"""Build local static shop profiles from a Global APK and saved JD item tables."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from pwm.game.global_item_data import read_selected_rows, require_rows
from inspect_dungeon_catalog import read_table


def build_profiles(apk_path, schema_path, table_dir, vendor, catalog_ids, bag_slots):
    import UnityPy

    schema = schema_path.read_text(encoding="utf-8-sig")
    with ZipFile(apk_path) as apk:
        rows, _ = read_table(UnityPy.load(apk.read("assets/ResData/common/table.data")),
                             schema, "StaticSystemshop", "JD")
    catalogs = {}
    for shop_id in catalog_ids:
        row = rows.get(shop_id)
        if row is None or row["m_IsOpen"] != 1 or row["m_Pnum"] <= 0:
            raise ValueError(f"StaticSystemshop[{shop_id}] has no open catalog")
        entries = zip(row["m_Pid"], row["m_MoneyType"], row["m_Price"], row["m_Level"], strict=True)
        catalogs[shop_id] = {str(index): (item, currency, price, level)
                             for index, (item, currency, price, level) in enumerate(entries) if item > 0}
        if len(catalogs[shop_id]) != row["m_Pnum"]:
            raise ValueError(f"Unexpected offer count in StaticSystemshop[{shop_id}]")

    wanted = {str(item) for offers in catalogs.values() for item, *_ in offers.values()}
    fields = ("BindType", "CanSell", "SellPrice", "SellMoneyType", "ProfessionRequire")
    items = read_selected_rows(table_dir, "CommonItem", fields, wanted)
    require_rows("CommonItem", items, wanted)
    if any(row["BindType"] not in ("0", "1") for row in items.values()):
        raise ValueError("The shop contains an unsupported CommonItem BindType")
    backpack = {"slots": bag_slots, "items": {key: {"bound": row["BindType"] == "1"} for key, row in items.items()}}
    for offers in catalogs.values():
        for index, (item, currency, price, level) in offers.items():
            row = items[str(item)]
            can_sell = row["CanSell"] == "1"
            offers[index] = {
                "item_id": item, "buy_currency": currency, "buy_price": price,
                "sell_currency": int(row["SellMoneyType"]) if can_sell else 0,
                "sell_price": int(row["SellPrice"]) if can_sell else 0,
                "min_level": max(0, level), "profession": int(row["ProfessionRequire"]),
            }
    primary = catalogs.pop(vendor["shop_id"])
    return {"shop": {**vendor, "offers": primary, "catalogs": catalogs}, "backpack_selection": backpack}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True, help="Local dump.cs for this APK")
    parser.add_argument("--item-tables", type=Path, required=True, help="Saved ResData/EN/Table directory")
    parser.add_argument("--vendor-profile", type=Path, required=True, help="Local shop JSON with a verified vendor")
    parser.add_argument("--additional-catalog", type=int, action="append", default=[])
    parser.add_argument("--bag-slots", type=int, required=True)
    args = parser.parse_args()
    vendor = json.loads(args.vendor_profile.read_text(encoding="utf-8"))
    catalog_ids = (vendor["shop_id"], *args.additional_catalog)
    if len(set(catalog_ids)) != len(catalog_ids):
        parser.error("Shop IDs must be unique")
    print(json.dumps(build_profiles(args.apk, args.schema, args.item_tables, vendor, catalog_ids, args.bag_slots),
                     indent=2))


if __name__ == "__main__":
    main()
