"""Install the native sworn formation and verified cooperative activities."""

import argparse
import json
import os
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_growth import alter_parent, native_rewards, objective, quest_row
from attach_quest_middle_reports import public_destinations
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import reference, relocate_document
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_contacts
from pwm.config.world import read_quest_profile
from pwm.game.global_game import SceneNpc, parse_scene
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions, validate_mission_rewards
from quest_g3_spirit import episode_ground

PACK = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-sworn-expeditions.toml"
PARENTS = {5101: 5100, 5103: 5102, 5107: 5106, 5109: 5108, 5110: 5109, 5111: 5110}
ACTIVITIES = {5107: 8, 5109: 7, 5110: 3, 5111: 9}


def verify_source(root, pack, apk, schema):
    """Match the native Circle gates, party encounter and activity catalog."""
    names = ("MisBase", "MisLimit", "MisBonus", "MisMultiCopyScene", "CopyScene", "BrotherhoodCopyscene", "SceneNpc")
    tables = {key: rows for key, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    keys = set(PARENTS)
    contacts = read_mission_contacts(root, {5101, 5103})
    rewards = {}
    for key, previous in PARENTS.items():
        row = tables["MisBase"][key]
        gate = tables["MisLimit"][row["m_LimitID"]]
        logic = 29 if key == 5101 else 15 if key == 5103 else 28
        if (
            row["m_IsClientMis"]
            or row["m_LogicType"] != logic
            or gate["m_LowLevel"] != 80
            or [item for item in gate["m_PreMisIDOr"] if item > 0] != [previous]
            or logic == 28
            and key not in tables["BrotherhoodCopyscene"]
        ):
            raise ValueError(f"Different native sworn prerequisites for {key}")
        rewards[key] = native_rewards(tables["MisBonus"][row["m_BonusID"]])
    entry = tables["MisMultiCopyScene"][tables["MisBase"][5103]["m_LogicID"][0]]
    idiom = pack["idiom"]
    native_actor = tables["SceneNpc"][801]
    if (
        tables["MisBase"][5101]["m_LogicID"][0] != 3
        or (entry["m_SceneID"], entry["m_EnterSceneID"], entry["m_EnterNpcDataID"]) != (295, 6, 11194)
        or tuple(entry[f"m_EnterPos{axis}"] for axis in "XYZ") != tuple(idiom["position"])
        or (native_actor["m_SceneID"], native_actor["m_DataID"]) != (6, idiom["data_id"])
        or tuple(native_actor[f"m_Pos{axis}"] for axis in "XYZ") != tuple(idiom["position"])
        or [(int(contacts[key]["AceptNpcSceneID"]), int(contacts[key]["AceptNpcDataID"])) for key in (5101, 5103)]
        != [(6, pack["elder"]["data_id"]), (6, idiom["data_id"])]
        or {row["mission_id"] for row in pack["expedition"]} != keys - {5101}
    ):
        raise ValueError("The native sworn circle route or size changed")
    for spec in pack["expedition"]:
        route = tables["CopyScene"][spec["copy_id"]]
        checked = localized_rows(root, "SceneClass", {spec["scene"]}, ("CopySceneID",))[spec["scene"]]
        if (
            int(checked["CopySceneID"]) != spec["copy_id"]
            or route["m_IsOpen"] != 1
            or route["m_ActivenessIndex"] != ACTIVITIES.get(spec["mission_id"], -1)
        ):
            raise ValueError(f"Unexpected native activity room {spec['scene']}")
    return rewards


def mount_contacts(root, start, scenes, pack, table):
    """Reuse the established Elder and mount the native Idiom contact."""
    actors, contacts = defaultdict(list), {}
    reachable = public_destinations(scenes, start.class_id)
    for name in ("elder", "idiom"):
        spec = pack[name]
        scene = scenes[spec["scene"]]
        key = spec["data_id"]
        row = table[key]
        point = scene.ground.resolve_entry(tuple(spec["position"]))
        expected = SceneNpc(spec["server_id"], key, point, spec.get("level", int(row["Level"])), int(row["ForceId"]))
        prior = [npc for npc in scene.npcs if npc.data_id == key or npc.server_id == expected.server_id]
        if prior and prior != [expected] or scene.class_id not in reachable or expected.force != 1:
            raise ValueError(f"Different or disconnected sworn contact {name}")
        radius = float(row["DialogRadius"])
        route_to(scene, scene.spawn, MissionArea(point, radius), dry_only=True)
        if not prior:
            actors[scene.class_id].append(expected)
        contacts[name] = {"data_id": key, "position": list(point), "radius": radius}
    return actors, contacts


def mount_room(root, spec, scenes, attributes, contacts):
    """Check all dry paths and stage the room alongside its exact opponent rules."""
    public = scenes[spec["entry_scene"]]
    if "entry_actor" in spec:
        contact = contacts["idiom"]
        if spec["entry_actor"] != contact["data_id"] or public.class_id != 6:
            raise ValueError("Unexpected checkpoint for a contact-bound sworn room")
        entry = contact
    else:
        point = public.ground.resolve_entry(tuple(spec["entry_position"]))
        entry = {"position": list(point), "radius": 4}
    route_to(public, public.spawn, MissionArea(tuple(entry["position"]), entry["radius"]), dry_only=True)
    layout = episode_ground(root, spec["scene"], 2, spec["native_source"], spec["spawn"])
    layout.update(exit_to=public.class_id, environment_id=1, safe_point_fallback=layout["spawn"])
    combat = []
    for target in spec["targets"]:
        attr = attributes[target["data_id"]]
        if attr["ForceId"] not in ("2", "3"):
            raise ValueError(f"Sworn opponent {target['data_id']} is not hostile")
        layout["npcs"].append(
            {
                "server_id": target["server_id"],
                "data_id": target["data_id"],
                "position": target["position"],
                "level": int(attr["Level"]),
                "force": int(attr["ForceId"]),
            }
        )
        combat.append(
            {
                "scene_class": spec["scene"],
                "server_id": target["server_id"],
                "hp": target["hp"],
                "shared_respawn_ms": 720000,
                "shared_corpse_ms": 1500,
            }
        )
    room = parse_scene(layout)
    for actor in room.npcs:
        if not room.ground.on_surface(actor.position) or room.ground.in_water(actor.position):
            raise ValueError(f"Sworn target {actor.data_id} has no checked ground")
        route_to(room, room.spawn, MissionArea(actor.position, 1), dry_only=True)
    rules = {
        "scene_class": spec["scene"],
        "entry_scene": public.class_id,
        "entry": entry,
        "members": 3,
        "rounds": spec["rounds"],
        "targets": [row["server_id"] for row in combat],
    }
    return layout, combat, rules


def rows_for(base, rewards, contacts, activities):
    """Connect the native branches and keep paid legacy reports readable."""
    before = {row["mission_id"]: row for row in base}
    if set(PARENTS) & before.keys() or {5100, 5102, 5104, 5106, 5108, 5112} - before.keys():
        raise ValueError("The sworn pack needs the existing predecessor chain and unused goal IDs")
    city = 6
    adds = [
        quest_row(
            5101,
            city,
            contacts["elder"],
            PARENTS[5101],
            rewards[5101],
            objective("form_brotherhood", 3),
            access={"min_level": 80},
        )
    ]
    for key, activity in activities.items():
        adds.append(
            quest_row(
                key,
                city,
                contacts["idiom"],
                PARENTS[key],
                rewards[key],
                {"sworn_expedition": activity},
                access={"min_level": 80},
            )
        )
    report = before[5112]
    replacements = {
        5102: alter_parent(before[5102], 5101),
        5104: alter_parent(before[5104], 5103),
        5112: alter_parent(
            report,
            None,
            prerequisite_any_of=[5111, 5107],
            legacy_admission={"prerequisite_id": report["prerequisite_id"]},
        ),
    }
    replacements[5112].pop("prerequisite_id")
    for row in (*adds, *replacements.values()):
        try:
            parse_mission(row, None)
        except ValueError as error:
            raise ValueError(f"Invalid sworn quest {row['mission_id']}: {error}") from error
    return adds, replacements


def assemble(configs, pack, apk, schema, output, combat_output, bag_output):
    """Write independent world, combat and backpack profiles, then reload them together."""
    outputs = (output, combat_output, bag_output)
    if len({*configs, *outputs}) != len(configs) + 3 or any(path.exists() for path in outputs):
        raise ValueError("Choose distinct unused output paths")
    launch, start, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in outputs):
        raise ValueError("Write new profiles outside the mounted resource tree")
    rewards = verify_source(root, pack, apk, schema)
    world = relocate_document(configs[0], output.parent, arguments=launch)
    profiles = world["scenario"]["profiles"]
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    ids = {spec["data_id"] for name, spec in pack.items() if name in ("elder", "idiom")}
    ids.update(target["data_id"] for spec in pack["expedition"] for target in spec["targets"])
    attr = localized_rows(root, "NpcAttr", ids, ("Level", "ForceId", "DialogRadius"))
    with cache_route_searches():
        additions, contacts = mount_contacts(root, start, scenes, pack, attr)
        append_scene_actors(world, additions)
        targets, activities = [], {}
        for spec in pack["expedition"]:
            if spec["scene"] in scenes:
                raise ValueError(f"Sworn room {spec['scene']} is already assigned")
            room, opponents, rules = mount_room(root, spec, scenes, attr, contacts)
            profiles["extra_scene"].append(toml_values(room))
            targets.extend(opponents)
            activities[spec["mission_id"]] = rules
    base = read_quest_profile(launch["game_quest"])
    added, rewired = rows_for(base, rewards, contacts, activities)
    profiles["quest"] = toml_values(place_followups(base, added, rewired))
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if combat_owner == configs[0]:
        raise ValueError("The reviewed world uses a separate inline combat layer")
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    bag = tomlkit.parse(Path(launch["game_bag"]).read_text(encoding="utf-8-sig"))
    templates = {row["item_id"] for reward in rewards.values() for row in reward.get("items", ())}
    localized_rows(root, "CommonItem", templates, ("MaxStackSize",), canonical_integers=True)
    for key in templates:
        bag["items"].setdefault(str(key), {"bound": True})
    profiles["bag"] = reference(bag_output, output.parent)
    support = [combat_output if config == combat_owner else config for config in configs[1:]]
    before = parse_missions(options["quest"])
    with ExitStack() as cleanup:
        for path, document in ((combat_output, combat), (bag_output, bag)):
            with path.open("x", encoding="utf-8") as stream:
                cleanup.callback(path.unlink)
                stream.write(tomlkit.dumps(document))
        stage = cleanup.enter_context(staged_toml(output, world))
        _, _, combined = load_profile([stage, *support])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != set(PARENTS) or any(
            after.get(key) != row for key, row in before.items() if key not in rewired
        ):
            raise ValueError("The sworn pack altered unrelated missions")
        if combined["combat"]["targets"] != [*options["combat"]["targets"], *targets]:
            raise ValueError("The sworn pack altered prior combat rules")
        validate_mission_rewards({key: after[key] for key in PARENTS}, parse_bag(combined["bag"]))
        if os.name == "nt":
            stage.rename(output)
        else:
            output.hardlink_to(stage)
        cleanup.pop_all()
        stage.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": sorted(PARENTS), "rewired": sorted(rewired)}


@cache_catalog_reads()
def main(argv=None):
    """Validate and compose the independent sworn expedition profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=PACK)
    for option in ("apk", "schema", "output", "combat-output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            assemble(
                [path.resolve() for path in args.config],
                read_profile_document(args.pack),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.combat_output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
