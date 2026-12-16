#!/usr/bin/env python3
"""Build a Global lab gather and recipe profile from APK and CDN resources."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from zipfile import ZipFile

from pwm.game.global_craft import Byproduct, COOKING, HERB_GATHERING, PRODUCT_DRUG
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_item_data import read_selected_rows, require_rows
from inspect_dungeon_catalog import read_table


def quantity(tables, name, entry_id, field):
    key = str(entry_id)
    rows = read_selected_rows(tables, name, (field,), {key})
    require_rows(name, rows, {key})
    amount = int(rows[key][field])
    if amount <= 0:
        raise ValueError(f"{name}[{entry_id}] {field} must be positive")
    return amount


def craft_profile(tables, positions, gathers, recipes, *, position_id, index, recipe_id, role, rich=False,
                  include_recipe_byproduct=False):
    point = positions[position_id]
    if not 0 <= index < len(point["m_IsFly"]) or point["m_IsFly"][index] not in (0, 1):
        raise ValueError(f"GatherScenePos[{position_id}] has no active point at index {index}")
    gather_id = point["m_GatherId"]
    gather = gathers[gather_id]
    recipe = recipes[recipe_id]
    recipe_skill = recipe["m_BelongTypeID"]
    if gather["m_LifeSkillType"] != HERB_GATHERING or recipe_skill not in (COOKING, PRODUCT_DRUG):
        raise ValueError("The lab profile supports herbal gathering, cooking and potion recipes")
    item = gather["m_Produce"]
    if item != recipe["m_MaterialID"] or item == recipe_id:
        raise ValueError(f"LifeSkillMaking[{recipe_id}] does not consume the gathered material")
    craft_source = {
        "scene_class": point["m_SceneId"], "pos_id": position_id, "index": index,
        "position": [point["m_Pos" + axis][index] for axis in "xyz"],
        "radius": gather["m_Radius"], "item_id": item,
        "quantity": quantity(tables, "Gather", gather_id, "RichProNum" if rich else "NormalProNum"),
        "vigor": gather["m_CostActiveValue"], "skill_level": gather["m_NeedSkillLevel"],
    }
    if rich:
        craft_source["rich"] = True
    craft_recipe = {
        "item_id": recipe_id, "quantity": quantity(tables, "LifeSkillMaking", recipe_id, "ProductNum"),
        "material_id": item, "material_quantity": recipe["m_MaterialNum"],
        "vigor": recipe["m_CostActiveValue"], "skill_level": recipe["m_NeedSkillLevel"],
    }
    if recipe_skill != COOKING:
        craft_recipe["skill_type"] = recipe_skill
    if include_recipe_byproduct:
        fields = ("ConconmitantID", "ConcomitantNum", "ConcomitantChance")
        key = str(recipe_id)
        rows = read_selected_rows(tables, "LifeSkillMaking", fields, {key})
        require_rows("LifeSkillMaking", rows, {key})
        row = rows[key]
        byproduct = Byproduct(int(row["ConconmitantID"]), int(row["ConcomitantNum"]), float(row["ConcomitantChance"]))
        if byproduct.item_id != recipe["m_ConconmitantID"]:
            raise ValueError(f"LifeSkillMaking[{recipe_id}] byproduct ID differs between APK and CDN")
        craft_recipe["byproduct"] = asdict(byproduct)
    return {**role, "source": craft_source, "recipe": craft_recipe}


def rank_profile(rows, starting_contribution, *, recipe_skill=COOKING):
    costs = {
        str(key): {"player_level": row["m_NeedPlayerLevel"], "contribution": row["m_CostContribute"],
                   "silver": row["m_CostSilver"]}
        for key, row in rows.items()
        if key // 1000 in (HERB_GATHERING, recipe_skill) and key % 1000 != 0
    }
    if not costs:
        raise ValueError("LifeSkillLevelUp has no rank costs for the selected skills")
    return {"starting_contribution": starting_contribution, "rows": costs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--schema", type=Path, required=True, help="matching IL2CPP dump.cs")
    parser.add_argument("--craft-tables", type=Path, required=True, help="CDN table directory with craft quantities")
    parser.add_argument("--position-id", type=int, required=True, help="GatherScenePos row ID")
    parser.add_argument("--point-index", type=int, required=True, help="zero-based index in the position row")
    parser.add_argument("--rich-gather-point", action="store_true", help="spawn the selected lab point as rich")
    parser.add_argument("--recipe-id", type=int, required=True, help="LifeSkillMaking row ID")
    parser.add_argument("--include-recipe-byproduct", action="store_true",
                        help="enable a lab recipe byproduct from the selected LifeSkillMaking row")
    parser.add_argument("--starting-vigor", type=int, required=True, help="laboratory role's initial Vigor")
    parser.add_argument("--min-role-level", type=int, required=True, help="level where the lab enables crafting")
    parser.add_argument("--gather-level", type=int, required=True, help="laboratory herbal gathering rank")
    parser.add_argument("--cooking-level", type=int, required=True, help="laboratory cooking rank")
    parser.add_argument("--potion-level", type=int, help="laboratory potion alchemy rank, 0 by default")
    parser.add_argument("--gather-limit", type=int, help="laboratory role's maximum number of successful gathers")
    parser.add_argument("--make-limit", type=int, help="laboratory role's maximum number of successful crafts")
    parser.add_argument("--include-ap-caps", action="store_true", help="include LevelUp Stamina caps for AP potions")
    parser.add_argument("--starting-contribution", type=int, help="enable rank tests with this initial guild contribution")
    args = parser.parse_args()
    role = {field: getattr(args, field) for field in ("starting_vigor", "min_role_level", "gather_level", "cooking_level")}
    ranks = (args.gather_level, args.cooking_level, args.potion_level or 0)
    if (not 0 <= args.starting_vigor < 2**31 or args.min_role_level < 1
            or any(not 0 <= rank < 1000 for rank in ranks)):
        parser.error("Provide valid laboratory Vigor, level and ranks")
    if args.starting_contribution is not None and not 0 <= args.starting_contribution < 2**31:
        parser.error("Provide a valid initial guild contribution")
    if args.potion_level is not None:
        role["potion_level"] = args.potion_level
    for field in ("gather_limit", "make_limit"):
        if (limit := getattr(args, field)) is not None:
            if not positive_item_integer(limit):
                parser.error("Craft limits must be positive integers")
            role[field] = limit

    import UnityPy

    try:
        schema = args.schema.read_text(encoding="utf-8-sig")
        with ZipFile(args.apk) as apk:
            archive = UnityPy.load(apk.read("assets/ResData/common/table.data"))
        positions, gathers, recipes = (
            read_table(archive, schema, table, "JD")[0] for table in ("GatherScenePos", "Gather", "LifeSkillMaking")
        )
        result = craft_profile(args.craft_tables, positions, gathers, recipes, position_id=args.position_id,
                               index=args.point_index, recipe_id=args.recipe_id, role=role, rich=args.rich_gather_point,
                               include_recipe_byproduct=args.include_recipe_byproduct)
        if args.starting_contribution is not None:
            costs, _ = read_table(archive, schema, "LifeSkillLevelUp", "JD")
            result["rank_up"] = rank_profile(costs, args.starting_contribution,
                                            recipe_skill=recipes[args.recipe_id]["m_BelongTypeID"])
        if args.include_ap_caps:
            levels, _ = read_table(archive, schema, "LevelUp", "JD")
            result["ap_caps"] = {str(level): row["m_Stamina"] for level, row in levels.items()}
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
