"""Attach the cooking supply and the collection and trial decisions it supports."""

import argparse
import csv
import json
from contextlib import ExitStack
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from attach_quest_choice_outcomes import compile_package
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import load_tables
from pwm.config.base import read_profile_document
from pwm.game.global_craft import parse_craft
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import MissionArea


def localized_item(path, mission, item):
    """Confirm the requested item appears in the mounted objective for this locale."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        objective = next(row for row in rows if row["Id"] == str(mission))
    with path.with_name("CommonItem_JD.txt").open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        product = next(row["Name"].strip() for row in rows if row["Id"] == str(item))
    return bool(product) and any(
        product.casefold() in objective[column].casefold() for column in ("ProgressText0", "TraceText0", "MainUIDec")
    )


def validate_supply(root, pack, apk, schema):
    """Check the original gather group, recipe costs and the localized item reference."""
    gather, recipe = pack["gather"], pack["recipe"]
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("Gather", "GatherScenePos", "LifeSkillMaking"))
    group = tables["GatherScenePos"][0][gather["pos_id"]]
    plant = tables["Gather"][0][group["m_GatherId"]]
    cooking = tables["LifeSkillMaking"][0][recipe["item_id"]]
    coordinates = [group[f"m_Pos{axis}"][gather["index"]] for axis in "xyz"]
    source_facts = [plant[col] for col in ("m_Produce", "m_Radius", "m_CostActiveValue", "m_NeedSkillLevel")]
    recipe_facts = [cooking[col] for col in ("m_MaterialID", "m_MaterialNum", "m_CostActiveValue", "m_NeedSkillLevel")]
    paths = sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisDictionary_JD.txt"))
    if (
        group["m_SceneId"] != gather["scene_class"]
        or coordinates != gather["position"]
        or source_facts != [gather[k] for k in ("item_id", "radius", "vigor", "skill_level")]
        or recipe_facts != [recipe[k] for k in ("material_id", "material_quantity", "vigor", "skill_level")]
        or recipe["material_id"] != gather["item_id"]
        or not paths
        or any(
            recipe["item_id"] != delivery["item_id"]
            or not all(localized_item(path, delivery["id"], delivery["item_id"]) for path in paths)
            for delivery in pack["item_reports"]
        )
    ):
        raise ValueError("The cooking supply disagrees with the mounted source, costs or required item")


def add_supply(document, bag, pack, bag_output):
    """Append the material and recipe while retaining the existing economy and equipment."""
    profiles = document["scenario"]["profiles"]
    gather, recipe = pack["gather"], pack["recipe"]
    craft = profiles["craft"]
    craft["additional_sources"] = [*craft.get("additional_sources", []), gather]
    craft["additional_recipes"] = [*craft.get("additional_recipes", []), recipe]
    for key in (gather["item_id"], recipe["item_id"]):
        bag["items"].setdefault(str(key), {"bound": False})
    profiles["bag"] = bag_output.name


def attach_collection_choice(config, pack_path, battle_config, apk, schema, output, combat_output, bag_output):
    """Create new sibling map, combat and bag layers for the verified collection choices."""
    world, combat, *support = config
    if output.parent != world.parent or bag_output.parent != world.parent or combat_output.parent != combat.parent:
        raise ValueError("Write new collection layers beside their respective source files")
    if len({output, combat_output, bag_output}) != 3 or any(p.exists() for p in (output, combat_output, bag_output)):
        raise ValueError("The new collection layers must have three distinct unused paths")
    settings, start, options = load_profile(config)
    pack = read_profile_document(pack_path)
    validate_supply(settings["game_profession_cdn_root"], pack, apk, schema)
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    gather = pack["gather"]
    scene = scenes[gather["scene_class"]]
    return_route = next((route for route in scene.feitian_routes if route.destination_scene == 11), None)
    if return_route is None or not any(
        route.destination_scene == scene.class_id for route in scenes[11].feitian_routes
    ):
        raise ValueError("Mount both Feitian directions before adding the collection choice")
    point = scene.ground.resolve_entry(gather["position"], recovery=True)
    if dist(point, gather["position"]) + 0.5 > gather["radius"]:
        raise ValueError("The collection point requires an unreachable height")
    walk = route_to(scene, tuple(scene.spawn), MissionArea(point, 0.5), dry_only=True, max_positions=40000)
    route_to(scene, walk[-1] if walk else point, return_route.entrance, dry_only=True, max_positions=40000)
    document = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
    bag_path = world.parent / document["scenario"]["profiles"]["bag"]
    bag = tomlkit.parse(bag_path.read_text(encoding="utf-8-sig"))
    add_supply(document, bag, pack, bag_output)
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        with staged_toml(world, document) as stage:
            _, _, adjusted = load_profile([stage, combat, *support])
            parse_craft(adjusted["craft"], parse_bag(adjusted["bag"]))
            report = compile_package([stage, combat, *support], pack_path, battle_config, output, combat_output)
        cleanup.pop_all()
    return report | {"bag": bag_output.name}


def main():
    """Compile the collection decisions against the same numeric data as the game world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World, combat, then support files")
    for option in ("pack", "battle-config", "apk", "schema", "output", "combat-output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    report = attach_collection_choice(
        [path.resolve() for path in args.config],
        args.pack,
        args.battle_config,
        args.apk,
        args.schema,
        args.output.resolve(),
        args.combat_output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
