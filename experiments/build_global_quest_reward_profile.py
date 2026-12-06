#!/usr/bin/env python3
"""Add fixed Global JD rewards to an authored laboratory quest profile."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from global_missions import parse_missions
from inspect_dungeon_catalog import read_table


def fixed_rewards(bonus_id, bonus):
    """Convert supported reward fields without resolving conditional item awards."""
    label = f"MisBonus[{bonus_id}]"
    if (bonus["m_ChoosedID"] > 0 or bonus["m_GoldIssueRandomId"] > 0
            or any(item > 0 for item in bonus["m_ProItemID"])
            or any(count > 0 for count in bonus["m_ProNum"])):
        raise ValueError(f"{label} has conditional rewards")

    items = []
    for ids, counts in (("m_ItemID", "m_ItemNum"), ("m_ToolID", "m_ToolNum")):
        if len(bonus[ids]) != len(bonus[counts]):
            raise ValueError(f"{label} has mismatched {ids}/{counts} arrays")
        for item, quantity in zip(bonus[ids], bonus[counts]):
            if (item > 0) != (quantity > 0):
                raise ValueError(f"{label} has an incomplete {ids}/{counts} pair")
            if item > 0:
                items.append({"item_id": item, "quantity": quantity})
    return {"experience": bonus["m_Exp"], "silver": bonus["m_Money"], "items": items}


def quest_profile_with_rewards(profile, missions, bonuses):
    """Fill rewards from MisBase.BonusID while retaining the authored quest route."""
    if profile is None:
        raise ValueError("A quest profile requires a mission object or array")
    parse_missions(profile)
    entries = profile if isinstance(profile, list) else [profile]
    generated = []
    for entry in entries:
        mission_id = entry["mission_id"]
        if entry.keys() & {"experience", "silver", "items"}:
            raise ValueError(f"Remove authored rewards from mission {mission_id} before importing")
        mission = missions.get(mission_id)
        if mission is None:
            raise ValueError(f"MisBase has no mission {mission_id}")
        bonus_id = mission["m_BonusID"]
        bonus = bonuses.get(bonus_id)
        if bonus is None:
            raise ValueError(f"MisBase[{mission_id}] references missing MisBonus[{bonus_id}]")
        generated.append({**entry, **fixed_rewards(bonus_id, bonus)})

    result = generated if isinstance(profile, list) else generated[0]
    parse_missions(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--schema", type=Path, required=True, help="Matching IL2CPP dump.cs")
    parser.add_argument("--quest-profile", type=Path, required=True, help="Authored quest JSON without rewards")
    args = parser.parse_args()

    import UnityPy

    try:
        schema = args.schema.read_text(encoding="utf-8-sig")
        profile = json.loads(args.quest_profile.read_text(encoding="utf-8"))
        with ZipFile(args.apk) as apk:
            archive = UnityPy.load(apk.read("assets/ResData/common/table.data"))
        missions, _ = read_table(archive, schema, "MisBase", "JD")
        bonuses, _ = read_table(archive, schema, "MisBonus", "JD")
        result = quest_profile_with_rewards(profile, missions, bonuses)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
