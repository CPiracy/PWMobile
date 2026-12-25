"""Attach the race-three AirBus report and four choices to an existing world."""

import argparse
import json
import os
import tomllib
from itertools import groupby, pairwise
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from audit_mission_limits import load_tables
from inspect_dungeon_catalog import poles_reference
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_airbus import parse_airbus
from pwm.game.global_game import parse_scene
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import MissionArea, parse_missions

TABLES = (
    "AirLine",
    "AirPath",
    "SceneClass",
    "SceneResource",
    "SceneBlockInfo",
    "SceneNpc",
    "NpcAttr",
)


def xyz(row):
    """Return the three source coordinates in scene axes."""
    return [round(row[f"m_Pos{axis}"], 2) for axis in "XYZ"]


def riding_profile(pack, tables):
    """Build boundary reports from the ordered path and authored save points.

    Args:
        pack: Reviewed boarding, save and timing settings.
        tables: Matching native line, path and scene tables by name.

    Returns:
        Boarding entry and passage scenes in route order.

    Raises:
        ValueError: The configured scene order, endpoint or timing diverges.
    """
    boarding = pack["boarding"]
    line = tables["AirLine"][boarding["line_id"]]
    path = sorted(
        (row for row in tables["AirPath"].values() if row["m_PathID"] == line["m_AirPathID"]),
        key=lambda row: row["m_PathIndex"],
    )
    segments = [(scene, list(nodes)) for scene, nodes in groupby(path, key=lambda row: row["m_SceneClassId"])]
    scenes = [scene for scene, _ in segments]
    targets = [row["scene_class"] for row in pack["transfers"]]
    if (
        len(set(scenes)) != len(scenes)
        or scenes != [boarding["scene_class"], *targets]
        or [node["m_PathIndex"] for node in path] != list(range(len(path)))
    ):
        raise ValueError("AirBus source needs the configured scene order and contiguous node indices")
    arrival = pack["arrival"]
    times = (
        0,
        *(row["min_travel_ms"] for row in pack["transfers"]),
        arrival["min_travel_ms"],
    )
    if (
        any(left >= right for left, right in pairwise(times))
        or dist(arrival["position"], xyz(path[-1])) > arrival["radius"]
    ):
        raise ValueError("AirBus milestones must advance and the landing must cover the last node")
    unlock = [key for key in line["m_UnlockMisID"] if key > 0]
    if any(branch["source_report"] not in unlock for branch in pack["branches"]):
        raise ValueError("Every source report must unlock the AirBus line")
    return (
        {
            **{key: value for key, value in boarding.items() if key != "npc_data_id"},
            "unlock_missions": unlock,
            "transfers": [
                target
                | {
                    "checkpoint_position": xyz(before[-1]),
                    "resume_position": xyz(after[0]),
                    "next_index": after[0]["m_PathIndex"],
                }
                for target, ((_, before), (_, after)) in zip(pack["transfers"], pairwise(segments), strict=True)
            ],
            "arrival": arrival | {"last_index": path[-1]["m_PathIndex"]},
        },
        scenes,
    )


def scene_profiles(root, pack, tables, ride, scenes, active):
    """Mount each destination on its own public block grid and verify its contacts.

    Args:
        root: Resolved local CDN root.
        pack: Authored route and report policy.
        tables: Numeric scene and NPC records.
        ride: Compiled boarding entry and both boundary anchors.
        scenes: Complete itinerary scene IDs.
        active: Existing configured and discovered scenes by class.

    Returns:
        Necessary scene overlays and the two quest contacts by actor ID.

    Raises:
        ValueError: A mounted destination, saved point or contact is invalid.
    """
    poles = {}
    for key in scenes:
        row = tables["SceneClass"][key]
        if row["m_Type"] not in (0, 1) or row["m_BlockID"] != 0:
            raise ValueError(f"AirBus scene {key} must use a public seamless block")
        path, origin, _ = poles_reference(
            row,
            tables["SceneResource"][row["m_SceneResource"]],
            tables["SceneBlockInfo"][row["m_BlockID"]],
        )
        if origin != "block-slot":
            raise ValueError(f"AirBus scene {key} requires its own block POLE")
        poles[key] = (root / "SubResPackage" / "Map" / Path(path).name).resolve(strict=True)
    goal_scene = scenes[-1]
    contacts, actors = {}, []
    for policy in (pack["report"], pack["choice"]):
        server_id = policy["npc_id"]
        row = tables["SceneNpc"][server_id]
        if row["m_SceneID"] != goal_scene:
            raise ValueError(f"AirBus contact {server_id} must be present in scene {goal_scene}")
        data_id = row["m_DataID"]
        attr = tables["NpcAttr"][data_id]
        contacts[server_id] = {
            "data_id": data_id,
            "position": xyz(row),
            "radius": attr["m_DialogRadius"],
        }
        actors.append(
            {
                "server_id": server_id,
                "data_id": data_id,
                "position": xyz(row),
                "level": attr["m_Level"],
                "force": attr["m_ForceId"],
            }
        )
    profiles = []
    for transfer in ride["transfers"]:
        key = transfer["scene_class"]
        final = key == goal_scene
        scene = active.get(key)
        position = transfer["position"]
        landing = ride["arrival"]["position"] if final else position
        profile = {
            "class_id": key,
            "ground_poles": str(poles[key]),
            "require_ground_contact": True,
        }
        if scene is None:
            profile["spawn"] = landing
            scene = parse_scene(profile)
        else:
            if (
                not scene.supports_public_return
                or not scene.require_ground_contact
                or scene.ground.payload != poles[key].read_bytes()
            ):
                raise ValueError(f"Existing AirBus scene {key} must use its public block POLE")
            profile["spawn"] = list(scene.spawn)
        for point in (position, landing):
            if scene.ground.in_water(point) or not scene.accepts_entry_position(point, scene.ground_profile):
                raise ValueError(f"AirBus scene {key} requires dry saved points")
        if final:
            report, choice = (
                MissionArea(tuple(contact["position"]), contact["radius"]) for contact in contacts.values()
            )
            arrived = route_to(scene, tuple(landing), report, dry_only=True)
            route_to(scene, arrived[-1] if arrived else tuple(landing), choice, dry_only=True)
            existing = {npc.server_id: npc for npc in scene.npcs}
            pending = []
            for actor in actors:
                npc = existing.get(actor["server_id"])
                if npc is None:
                    pending.append(actor)
                elif npc.data_id != actor["data_id"] or dist(npc.position, actor["position"]) >= 0.01:
                    raise ValueError(f"AirBus NPC {actor['server_id']} collides with an existing actor")
            if pending:
                profile["npcs"] = pending
        if key not in active or "npcs" in profile:
            profiles.append(profile)
    return profiles, contacts


def append_scene_profiles(profiles, additions):
    """Append new public mounts or extend editable inline scenes with only new actors."""
    extra = profiles["extra_scene"]
    inline = {row["class_id"]: row for row in (profiles["scene"], *extra) if isinstance(row, dict)}
    for profile in additions:
        existing = inline.get(profile["class_id"])
        if existing is None:
            extra.append(tomlkit.item(profile))
        else:
            existing.setdefault("npcs", tomlkit.aot()).extend(tomlkit.item(profile["npcs"]))


def attach_quests(rows, pack, scene, contacts, bag_ids):
    """Add the route report and menus while retaining each legacy heir's contract.

    Args:
        rows: Mutable inline quest array from the editable input world.
        pack: Authored report, rewards and ordered choice pairs.
        scene: Destination scene class.
        contacts: Verified actor bindings for the report and choices.
        bag_ids: Item IDs successfully loaded in the active backpack.

    Returns:
        Added mission IDs and existing heirs that gained a second route.

    Raises:
        ValueError: An offered ID is taken or a required route or item is absent.
    """
    report, menu = pack["report"], pack["choice"]
    branches = pack["branches"]
    by_id = {row["mission_id"]: row for row in rows}
    added = [report["mission_id"], *(row["mission_id"] for row in branches)]
    parents = [row["source_report"] for row in branches]
    heirs = [branch[side] for branch in branches for side in ("left", "right")]
    professions = [row["profession"] for row in branches]
    if (
        len(set(added)) != len(added)
        or set(added) & by_id.keys()
        or len(set(heirs)) != len(heirs)
        or len(set(parents)) != len(parents)
        or len(set(professions)) != len(professions)
        or not set(parents + heirs) <= by_id.keys()
    ):
        raise ValueError("AirBus pack requires distinct new quests and existing source reports and heirs")
    for key in heirs:
        row = by_id[key]
        if "choice_prerequisite" in row or "choice_alternative" in row or row.get("action") != {"speak": True}:
            raise ValueError(f"AirBus heir {key} must be an unmodified legacy dialogue")

    items = report.get("items", [])
    missing_items = {item["item_id"] for item in items} - set(bag_ids)
    if missing_items:
        raise ValueError(f"AirBus report reward is absent from the bag catalog: {sorted(missing_items)}")
    rows.append(
        tomlkit.item(
            dict(
                scene_class=scene,
                mission_id=report["mission_id"],
                npc=contacts[report["npc_id"]],
                prerequisite_any_of=parents,
                airbus_prerequisite=pack["boarding"]["line_id"],
                access={"professions": professions, "min_level": menu["minimum_level"]},
                action={"speak": True},
                silver=report["silver"],
                skill_soul=report["skill_soul"],
                **({"items": items} if items else {}),
            )
        )
    )
    for branch in branches:
        key = branch["mission_id"]
        rows.append(
            tomlkit.item(
                {
                    "scene_class": scene,
                    "mission_id": key,
                    "npc": contacts[menu["npc_id"]],
                    "prerequisite_id": report["mission_id"],
                    "access": {
                        "professions": [branch["profession"]],
                        "min_level": menu["minimum_level"],
                    },
                    "action": {
                        "choose_branch": {
                            "left_mission_id": branch["left"],
                            "right_mission_id": branch["right"],
                            "left_deltas": menu["left_deltas"],
                            "right_deltas": menu["right_deltas"],
                        }
                    },
                    "experience": menu["experience"],
                    "silver": menu["silver"],
                    "skill_soul": menu["skill_soul"],
                }
            )
        )
        for side in ("left", "right"):
            row = by_id[branch[side]]
            row.update(choice_prerequisite=key, choice_alternative=True)
    return added, heirs


@cache_catalog_reads()
def attach(config, pack_path, apk, schema, output):
    """Compile a new sibling world, keeping relative paths and existing overlays.

    Args:
        config: The editable world followed by its active companion layers.
        pack_path: Numerical authoring policy.
        apk: Authorized local APK with the matching native tables.
        schema: Local declaration file for the table reader.
        output: New world file beside its editable base.

    Returns:
        IDs and scene classes in the compiled overlay.

    Raises:
        ValueError: Compilation would overwrite an input, route or scene.
    """
    world_file = config[0]
    if output.parent != world_file.parent or output.exists():
        raise ValueError("Write a new sibling output next to the editable world")
    with pack_path.open("rb") as stream:
        pack = tomllib.load(stream)
    settings, primary, options = load_profile(config)
    active = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    root = settings["game_profession_cdn_root"]
    tables = {
        name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), TABLES).items()
    }
    ride, itinerary = riding_profile(pack, tables)
    source = active[itinerary[0]]
    if not any(
        npc.data_id == pack["boarding"]["npc_data_id"] and dist(npc.position, ride["position"]) < 0.01
        for npc in source.npcs
    ):
        raise ValueError("AirBus boarding point must match the existing source actor")
    scenes, contacts = scene_profiles(root, pack, tables, ride, itinerary, active)
    world = tomlkit.parse(world_file.read_text(encoding="utf-8-sig"))
    profiles = world["scenario"]["profiles"]
    routes = profiles.setdefault("airbus", tomlkit.aot())
    if len(options.get("airbus") or ()) != len(routes) or any(row["line_id"] == ride["line_id"] for row in routes):
        raise ValueError("AirBus route already exists or its profile is owned by a companion")
    rows = profiles["quest"]
    item_catalog = parse_bag(options["bag"])
    added, heirs = attach_quests(rows, pack, itinerary[-1], contacts, item_catalog.items if item_catalog else ())
    append_scene_profiles(profiles, scenes)
    routes.append(tomlkit.item(ride))
    with staged_toml(world_file, world) as candidate:
        _, primary, options = load_profile([candidate, *config[1:]])
        missions = parse_missions(options["quest"])
        mounted = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
        parse_airbus(options["airbus"], mounted, missions)
        if os.name == "nt":
            candidate.rename(output)
        else:
            output.hardlink_to(candidate)
    return {
        "added": added,
        "alternative_routes": heirs,
        "scenes": itinerary[1:],
        "ordinary_rules": len(missions),
    }


def main():
    """Read explicit local inputs and write one new scenario world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for name in ("pack", "apk", "schema", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                args.pack,
                args.apk,
                args.schema,
                args.output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
