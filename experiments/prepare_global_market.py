"""Prepare the Riverside lab catalog from a matching Global APK and IL2CPP dump."""

import argparse
import json
from pathlib import Path
import zipfile

from inspect_dungeon_catalog import read_table, sha256


CATALOG_FIELDS = {
    "quota": "m_QuotaValue", "currency": "m_MoneyType", "price_min": "m_PriceMin",
    "price_max": "m_PriceMax", "price_step": "m_PriceStep",
}


def minute_of_day(clock):
    hour, rest = divmod(clock, 10000)
    minute, second = divmod(rest, 100)
    if not 0 <= hour < 24 or not 0 <= minute < 60 or second:
        raise ValueError(f"Market hour cannot be represented in minutes: {clock}")
    return hour * 60 + minute


def windows(row):
    return [
        [minute_of_day(start), minute_of_day(end)]
        for start, end in zip(row["m_StartTime"], row["m_EndTime"], strict=True)
        if (start, end) != (-1, -1)
    ]


def prepare(apk_path, dump_path, settings, *, all_day=False):
    import UnityPy

    with zipfile.ZipFile(apk_path) as apk:
        metadata = apk.read("assets/bin/Data/Managed/Metadata/global-metadata.dat")
        if sha256(metadata) != sha256((dump_path / "global-metadata.dat").read_bytes()):
            raise ValueError("The IL2CPP dump does not match the APK metadata")
        archive = UnityPy.load(apk.read("assets/ResData/common/table.data"))
    schema = (dump_path / "out" / "dump.cs").read_text(encoding="utf-8-sig")
    if not isinstance(settings, dict):
        raise ValueError("Expected a JSON object of Riverside lab settings")
    config = dict(settings)
    item_ids, entrance_id = config.pop("item_ids", None), config.pop("entrance_npc", None)
    if (not isinstance(item_ids, list) or not item_ids or any(type(item) is not int for item in item_ids)
            or len(set(item_ids)) != len(item_ids) or type(entrance_id) is not int):
        raise ValueError("Specify a SceneNpc entrance row and a list of distinct catalogue item IDs")
    catalog, _ = read_table(archive, schema, "P2PSaleCatalog", "JD")
    schedule, _ = read_table(archive, schema, "P2PSaleOpenTime", "JD")
    scenes, _ = read_table(archive, schema, "SceneNpc", "JD")
    if any(item not in catalog for item in item_ids) or entrance_id not in scenes:
        raise ValueError("An item or the entrance is missing from the original tables")
    if not schedule:
        raise ValueError("The original market schedule is empty")
    daily_windows = [windows(row) for row in schedule.values()]
    if not all_day and any(day != daily_windows[0] for day in daily_windows[1:]):
        raise ValueError("The market schedule must be the same each day for this lab")
    entrance = scenes[entrance_id]
    config.update(
        items={str(item): {key: catalog[item][field] for key, field in CATALOG_FIELDS.items()} for item in item_ids},
        scene_class=entrance["m_SceneID"],
        npc_data_id=entrance["m_DataID"],
        open_windows=[[0, 1440]] if all_day else daily_windows[0],
    )
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("dump", type=Path)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--all-day", action="store_true", help="enable all-day market access in the lab profile")
    args = parser.parse_args()
    try:
        settings = json.loads(args.settings.read_text(encoding="utf-8"))
        config = prepare(args.apk, args.dump, settings, all_day=args.all_day)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    print(json.dumps(config, indent=2))


if __name__ == "__main__":
    main()
