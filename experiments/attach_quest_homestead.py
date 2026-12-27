"""Mount independent Homestead quests on a validated local Global profile."""

import argparse
import json
import os
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_middle_reports import public_destinations
from attach_quest_progression_levels import publish_profiles
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import reference, relocate_document
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.homestead import HomeWork
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    read_mission_contacts,
)
from pwm.config.world import read_quest_profile
from pwm.game.global_game import SceneNpc, validate_home
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MissionArea,
    parse_missions,
    validate_mission_rewards,
)
from pwm.game.global_shop import parse_shop
from quest_g3_spirit import episode_ground

CONFIG = Path(__file__).resolve().parents[1] / "prototype/config/acceptance"
STORY = {
    5579: (5578, 13, 55790, "visit_self", None),
    5558: (5579, 44, 2, "unlock", 2),
    5559: (5558, 13, 999, "produce", 2),
    5560: (5559, 44, 3, "unlock", 3),
    5561: (5560, 13, 999, "produce", 3),
    5562: (5561, 44, 4, "unlock", 4),
    5563: (5562, 13, 999, "produce", 4),
    5564: (5563, 13, 999, "upgrade", 601),
    5565: (5564, 13, 999, "upgrade", 701),
}
DAILIES = {
    5566: "produce",
    5567: "collect",
    5568: "craft",
    5569: "take",
    5570: "visit_guest",
    5571: "study",
    5572: "fortune",
    5573: "pray",
    5574: "donate",
}


def mount_contact(root, scene, spec, dictionary_row, prefix):
    """Reuse an identical mounted contact or install its checked native actor."""
    actor = spec["data_id"]
    native = tuple(float(dictionary_row[f"{prefix}Pos{axis}"]) for axis in "XYZ")
    if (
        int(dictionary_row[f"{prefix}NpcDataID"]) != actor
        or int(dictionary_row[f"{prefix}NpcSceneID"]) != scene.class_id
        or dictionary_row[f"{prefix}IsFly"] != "0"
        or native != tuple(spec["native_position"])
    ):
        raise ValueError(f"Different native mission contact for actor {actor}")
    attrs = localized_rows(root, "NpcAttr", {actor}, ("Level", "ForceId", "DialogRadius"))[actor]
    native_ground = scene.ground.resolve_entry(native)
    point = tuple(spec.get("grounded_position", native_ground))
    radius = float(attrs["DialogRadius"])
    expected = SceneNpc(spec["server_id"], actor, point, int(attrs["Level"]), int(attrs["ForceId"]))
    if not scene.ground.on_surface(point) or scene.ground.in_water(point) or expected.force != 1:
        raise ValueError(f"Unusable public home quest contact {actor}")
    with cache_route_searches():
        route_to(scene, scene.spawn, MissionArea(point, radius), dry_only=True, max_positions=40_000)
    existing = [npc for npc in scene.npcs if npc.data_id == actor or npc.server_id == expected.server_id]
    if existing and existing != [expected]:
        raise ValueError(f"Mounted actor {actor} does not match the new mission")
    return (None if existing else expected), {"position": list(point), "data_id": actor, "radius": radius}


def native_rewards(row):
    """Preserve native item quantities, silver and spirit without placeholder IDs."""
    items = [
        {"item_id": key, "quantity": quantity}
        for key, quantity in zip(row["m_ToolID"], row["m_ToolNum"], strict=True)
        if key > 0 and quantity > 0
    ]
    return {
        **({"items": items} if items else {}),
        **({"silver": row["m_Money"]} if row["m_Money"] > 0 else {}),
        **({"skill_soul": row["m_SkillSoul"]} if row["m_SkillSoul"] > 0 else {}),
    }


def verify_native(work, house, apk, schema):
    """Validate mission IDs and their home facilities against the selected Global build."""
    names = (
        "MisBase",
        "MisLimit",
        "MisBonus",
        "HomeScene",
        "HomeZone",
        "HomeBuildingLevelup",
        "HomeBuildingInfo",
        "HomeSeedItem",
        "HomeProduceOperaDefine",
        "HomePray",
        "HomeAtmosphereGeo",
        "HomeFortuneTellingResult",
        "FortuneEquip",
    )
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    installed = tables["HomeScene"][1]
    if installed["m_SceneClassId"] != house["scene"]:
        raise ValueError("Unexpected native template for Homestead")
    expected = {
        key: (12, logic, logic_id, house["minimum_level"], predecessor, int(key != 5579), False)
        for key, (predecessor, logic, logic_id, _, _) in STORY.items()
    }
    expected.update({key: (5, 35 + key - 5566, 1, house["minimum_level"], None, 0, True) for key in DAILIES})
    expected[7793] = 8, 39, 3, 20, None, 0, True
    rewards = {}
    for key, shape in expected.items():
        row = tables["MisBase"][key]
        gate = tables["MisLimit"][row["m_LimitID"]]
        predecessors = [value for value in gate["m_PreMisIDOr"] if value > 0]
        if (
            row["m_IsClientMis"]
            or len(predecessors) > 1
            or (
                row["m_MisType"],
                row["m_LogicType"],
                row["m_LogicID"][0],
                gate["m_LowLevel"],
                next(iter(predecessors), None),
                row["m_AutoAccept"],
                bool(gate["m_IsLoop"]),
            )
            != shape
        ):
            raise ValueError(f"Unexpected native Homestead rule {key}")
        rewards[key] = native_rewards(tables["MisBonus"][row["m_BonusID"]])
    for spec in work.production:
        zone, seed = tables["HomeZone"][spec.zone], tables["HomeSeedItem"][spec.seed]
        building = tables["HomeBuildingInfo"][spec.facility_id]
        if (
            zone["m_DefaultUnlockState"] != 0
            or (zone["m_ConsumeItemId"], zone["m_ConsumeItemNum"])
            != (work.unlock_material.item_id, work.unlock_material.quantity)
            or (
                seed["m_SeedType"],
                seed["m_MaturityTimeBase"],
                seed["m_WastelandTime"],
                seed["m_OutPutBase"],
                seed["m_StealReward"],
            )
            != (spec.resource + 4, spec.duration, spec.expires_after, spec.output, spec.guest_output)
            or (building["m_Type"], building["m_BuildingLevel"]) != (spec.resource + 4, 1)
        ):
            raise ValueError(f"Unexpected native zone or production data for {spec.zone}")
    buildings = tables["HomeBuildingInfo"]
    for spec in work.construction:
        old, new = (buildings[value] for value in (spec.previous_id, spec.next_id))
        native = tables["HomeBuildingLevelup"][old["m_Type"] * 100 + 1]
        if (
            old["m_Type"] != new["m_Type"]
            or (old["m_BuildingLevel"], new["m_BuildingLevel"]) != (1, 2)
            or spec.raises_home_level != (old["m_Type"] == 1)
            or [native[f"m_LevelupNeed{kind}Value"] for kind in ("Plant", "Tame", "Mining")] != spec.required_resources
            or (native["m_LevelupCostItemId"], native["m_LevelupCostItemNum"])
            != (spec.material.item_id, spec.material.quantity)
        ):
            raise ValueError(f"Unexpected native home upgrade {spec.previous_id}")
    stock = next(row for row in buildings.values() if row["m_SourceId"] == work.donated_item)
    operations = {(row["m_ProduceType"], row["m_OperationId"]) for row in tables["HomeProduceOperaDefine"].values()}
    if (
        not {(kind, operation) for kind in range(3) for operation in (0, 1, 7)} <= operations
        or not stock["m_CanDonate"]
        or stock["m_DonateTribeContribute"] != work.donation_contribution
        or tables["HomePray"][1]["m_AtmosphereCost"] != work.prayer_cost
        or tables["HomeAtmosphereGeo"][1]["m_AtmosphereGain"] != work.atmosphere_gain
        or not set(work.fortune_results) <= tables["HomeFortuneTellingResult"].keys()
        or work.study_item not in tables["FortuneEquip"]
    ):
        raise ValueError("Native production operations, donation or ritual records changed")
    return rewards


def native_trial_professions(apk, schema, creation_models):
    """Expand the unrestricted native Homestead trial to the installed professions."""
    names = ("MisBase", "MisLimit")
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), names)
    row = tables["MisBase"][0][5577]
    gate = tables["MisLimit"][0][row["m_LimitID"]]
    professions = sorted({job for job, _ in creation_models or ()})
    if (
        not professions
        or (row["m_MisType"], row["m_LogicType"], row["m_IsClientMis"], row["m_AutoAccept"]) != (12, 7, 0, 0)
        or [value for value in gate["m_PreMisIDOr"] if value > 0] != [5576]
        or (gate["m_LowLevel"], gate["m_ProfessionID"], gate["m_IsLoop"]) != (79, -1, 0)
    ):
        raise ValueError("Unexpected native Homestead trial admission")
    return professions


def broaden_trial(row, professions):
    """Change only the profession selection on the existing local trial."""
    copy = row.get("action", {}).get("copy_scene", {})
    if (
        row.get("mission_id") != 5577
        or row.get("prerequisite_id") != 5576
        or copy.get("scene_class") != 188
        or "profession" in copy
        or copy.get("professions") not in ([4, 5, 7, 12], professions)
    ):
        raise ValueError("Unexpected local Homestead trial rule")
    return row | {"action": row["action"] | {"copy_scene": copy | {"professions": professions}}}


def verify_trial_patch(before, after, professions):
    """Ensure the existing trial, targets and earned or pending rewards remain compatible."""
    expected = replace(before, copy_scene=replace(before.copy_scene, professions=tuple(professions)))
    if after != expected:
        raise ValueError("The Homestead trial patch changed another rule")


def repair_trial(configs, apk, schema, output):
    """Rewrite only the Homestead trial admission on an already mounted world."""
    if output in configs or output.exists():
        raise ValueError("Choose an unused world path")
    settings, _, options = load_profile(configs)
    if output.is_relative_to(Path(settings["game_profession_cdn_root"])):
        raise ValueError("Write profiles outside the mounted resource tree")
    before = parse_missions(options["quest"])
    professions = native_trial_professions(apk, schema, options.get("creation_models"))
    rows = read_quest_profile(settings["game_quest"])
    if sum(row["mission_id"] == 5577 for row in rows) != 1:
        raise ValueError("Use a profile containing one existing local Homestead trial")
    profiles = relocate_document(configs[0], output.parent, arguments=settings)
    profiles["scenario"]["profiles"]["quest"] = toml_values(
        [broaden_trial(row, professions) if row["mission_id"] == 5577 else row for row in rows]
    )
    with staged_toml(output, profiles) as staging:
        _, _, combined = load_profile([staging, *configs[1:]])
        after = parse_missions(combined["quest"])
        verify_trial_patch(before[5577], after[5577], professions)
        if before.keys() != after.keys() or any(after[key] != rule for key, rule in before.items() if key != 5577):
            raise ValueError("The trial patch altered unrelated missions")
        publish_profiles(((staging, output),))
    return {"updated": 5577, "profession_ids": professions, "mission_count": len(after)}


def mission_rows(base, pack, rewards, contacts, winter, balance, professions):
    """Restore the native chain and preserve existing paid or accepted mission rows."""
    houses = pack["home"]
    owned = {row["mission_id"]: row for row in base}
    new_ids = (set(STORY) | set(DAILIES) | {7793}) - {5559}
    if new_ids.intersection(owned) or {5559, 5577, 5578} - owned.keys():
        raise ValueError("The home pack requires 5577, the existing 5559/5578, and fresh target IDs")
    old = owned[5578]
    if old.get("prerequisite_id") not in (5559, 5577):
        raise ValueError("Unexpected predecessor for the existing Cloud Knot assignment")
    rewired = {5577: broaden_trial(owned[5577], professions), 5578: dict(old, prerequisite_id=5577)}
    story = list(STORY)
    additions = []
    for index, key in enumerate(story):
        parent, _, _, operation, target = STORY[key]
        rule = {"operation": operation}
        if target is not None:
            rule["target"] = target
        row = {
            "mission_id": key,
            "scene_class": houses["exit_scene"] if key == 5579 else houses["scene"],
            "npc": contacts[0] if key == 5579 else None,
            "prerequisite_id": parent,
            "action": {"home_objective": rule},
            **rewards[key],
        }
        if key == 5579:
            row["access"] = {"min_level": houses["minimum_level"]}
            row["items"] = [
                {"item_id": pack["work"]["unlock_material"]["item_id"], "quantity": houses["legacy_cloud_knots"]}
            ]
        if index + 1 < len(story):
            row["auto_accept_next"] = story[index + 1]
        if key == 5559:
            rewired[key] = row
        else:
            additions.append(row)
    for key, operation in DAILIES.items():
        additions.append(
            {
                "mission_id": key,
                "scene_class": houses["scene"],
                "npc": None,
                "prerequisite_id": None,
                "action": {"home_objective": {"operation": operation}},
                "repeat_daily": True,
                "access": {"min_level": houses["minimum_level"]},
                **rewards[key],
            }
        )
    goal = next(row for row in balance["goals"] if 7793 in row.get("ids", ()))
    if goal["kind"] != "visit_house" or goal["counts"] != [3] or rewards[7793]:
        raise ValueError("The winter assignment requires the reviewed three-home fallback payout")
    additions.append(
        {
            "mission_id": 7793,
            "scene_class": winter["scene"],
            "npc": contacts[1],
            "prerequisite_id": None,
            "action": {"home_objective": {"operation": "visit_guest", "count": goal["counts"][0]}},
            "repeat_daily": True,
            "offer_window": winter["offer_window"],
            "access": {"min_level": 20},
            **balance["payouts"][goal["pay"]],
        }
    )
    return place_followups(base, additions, rewired), new_ids, set(rewired)


def mount_home(root, document, mounted, pack, winter):
    """Install the native terrain, contacts and the private-scene configuration."""
    start, options = mounted
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    scenario = document["scenario"]
    profiles = scenario["profiles"]
    house = pack["home"]
    exit_class = house["exit_scene"]
    if house["scene"] in scenes or "home_scene" in profiles or options.get("home_scene") is not None:
        raise ValueError("The base already installs a Homestead template")
    if exit_class not in public_destinations(scenes, start.class_id) or start.class_id not in public_destinations(
        scenes, exit_class
    ):
        raise ValueError("The home exit requires a connected public port")
    if (winter["scene"], winter["coordinator"], winter["server_id"]) != tuple(
        pack["holiday"][key] for key in ("scene", "data_id", "server_id")
    ):
        raise ValueError("The holiday coordinator differs from the shared winter program")
    localized = read_mission_contacts(root, {5579, 7793})
    actors, contacts = defaultdict(list), []
    for name, quest_id, prefix in (("butler", 5579, "Acept"), ("holiday", 7793, "Comit")):
        spec = pack[name]
        npc, contact = mount_contact(root, scenes[spec["scene"]], spec, localized[quest_id], prefix)
        if npc is not None:
            actors[spec["scene"]].append(npc)
        contacts.append(contact)
    append_scene_actors(document, actors)
    home = episode_ground(root, house["scene"], 6, -1, house["spawn"])
    home.update(
        exit_to=exit_class,
        exit_position=contacts[0]["position"],
        home_grid_origin=house["grid_origin"],
        home_stats=dict(zip(("level", "plant", "tame", "mining"), (house["level"], *house["resources"]), strict=True)),
        home_workshop=True,
        home_work=pack["work"],
    )
    profiles["home_scene"] = toml_values(home)
    scenario["home_min_level"] = house["minimum_level"]
    scenario["homestead_map"] = True
    return contacts


def assemble(configs, pack, winter, balance, apk, schema, output, bag_output):
    """Write a separate checked home profile and its expanded inventory catalog."""
    if len({output, bag_output, *configs}) != len(configs) + 2 or any(path.exists() for path in (output, bag_output)):
        raise ValueError("Choose distinct unused world and bag paths")
    settings, start, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in (output, bag_output)):
        raise ValueError("Write profiles outside the mounted resource tree")
    work = HomeWork.model_validate(pack["work"])
    rewards = verify_native(work, pack["home"], apk, schema)
    document = relocate_document(configs[0], output.parent, arguments=settings)
    contacts = mount_home(root, document, (start, options), pack, winter)
    profile = document["scenario"]["profiles"]
    before = parse_missions(options["quest"])
    base = read_quest_profile(settings["game_quest"])
    professions = native_trial_professions(apk, schema, options.get("creation_models"))
    rows, added, rewired = mission_rows(base, pack, rewards, contacts, winter, balance, professions)
    profile["quest"] = toml_values(rows)
    profile["bag"] = reference(bag_output, output.parent)

    vendor, shop = pack["vendor"], options["shop"]
    if shop is None or any(shop[key] != vendor[key] for key in ("scene_class", "npc_data_id")):
        raise ValueError("Use the configured public Home provisioner")
    sales = document.setdefault("economy", {}).setdefault("shop", {})
    offers = vendor["offers"]
    if any(key in sales or not 1 <= int(key) <= 79 for key in offers):
        raise ValueError("The local Home supply positions are unavailable")
    sales.update(offers)
    bag = tomlkit.parse(Path(settings["game_bag"]).read_text(encoding="utf-8-sig"))
    templates = work.required_items | {item["item_id"] for row in rewards.values() for item in row.get("items", ())}
    localized_rows(root, "CommonItem", templates, ("MaxStackSize",), canonical_integers=True)
    for item in templates:
        bag["items"].setdefault(str(item), {"bound": item not in {offer["id"] for offer in offers.values()}})
    document.add(tomlkit.comment("Homestead work and quests are checked by attach_quest_homestead.py."))
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        staging = cleanup.enter_context(staged_toml(output, document))
        _, primary, combined = load_profile([staging, *configs[1:]])
        after = parse_missions(combined["quest"])
        verify_trial_patch(before[5577], after[5577], professions)
        if after.keys() - before.keys() != added or any(
            after.get(key) != row for key, row in before.items() if key not in rewired
        ):
            raise ValueError("The home pack changed unrelated mission rules")
        inventory = parse_bag(combined["bag"])
        settings_model = ConfigFiles.load([staging, *configs[1:]]).model
        trades = parse_shop(combined["shop"], inventory, offers=settings_model.economy.shop)
        for key, offer in offers.items():
            rule = trades.catalogs[trades.shop_id][int(key)]
            if (rule.item_id, rule.buy_price, rule.quantity) != tuple(
                offer[key] for key in ("id", "price", "quantity")
            ):
                raise ValueError("The live shop omitted a Home supply")
        scenes = {scene.class_id: scene for scene in (primary, *combined["extra_scenes"])}
        validate_home(combined["home_scene"], combined["home_min_level"], scenes, inventory)
        validate_mission_rewards({key: after[key] for key in added | rewired}, inventory)
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
        cleanup.pop_all()
        staging.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": sorted(added), "rewired": sorted(rewired)}


@cache_catalog_reads()
def main(argv=None):
    """Mount verified quest rows and one checked native Homestead template."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=CONFIG / "quest-homestead.toml")
    parser.add_argument("--balance", type=Path, default=CONFIG / "quest-balance.toml")
    parser.add_argument("--repair-trial-only", action="store_true", help="Update admission on an existing Home world")
    parser.add_argument("--winter", type=Path, help="Shared winter program containing the offer window")
    parser.add_argument("--bag-output", type=Path)
    for option in ("apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    configs = [path.resolve() for path in args.config]
    if args.repair_trial_only:
        if args.bag_output or args.winter:
            parser.error("--repair-trial-only uses the mounted bag and winter settings")
        print(json.dumps(repair_trial(configs, args.apk, args.schema, args.output.resolve())))
        return
    if args.winter is None or args.bag_output is None:
        parser.error("--winter and --bag-output are required when mounting Homestead work")
    print(
        json.dumps(
            assemble(
                configs,
                read_profile_document(args.pack),
                read_profile_document(args.winter)["winter"],
                read_profile_document(args.balance),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
