"""Install local Global battlefield and Mushroom Village tutorials."""

import argparse
import json
import os
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_growth import native_rewards, quest_row
from attach_quest_supplies import place_followups
from audit_mission_limits import load_tables
from prepare_quest_world import relocate_document
from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.world import read_quest_profile
from pwm.game.global_game import parse_scene
from pwm.game.global_missions import MissionArea, parse_missions
from quest_g3_spirit import episode_ground

PACK = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-activity-matches.toml"
NATIVE = {4645: (13, 999, 79, None), 8149: (13, 999, 55, 8148), 8161: (3, 81470, 30, 8160)}


def verify_source(root, pack, apk, schema):
    """Verify typed rewards, thresholds, distinct introductions and exact room types."""
    names = ("MisBase", "MisLimit", "MisBonus", "CopyScene", "BattleFieldCopyScene")
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    missions, gates = tables["MisBase"], tables["MisLimit"]
    rewards = {}
    for key, (logic, parameter, level, parent) in NATIVE.items():
        row = missions[key]
        gate = gates[row["m_LimitID"]]
        if (row["m_IsClientMis"], row["m_MisType"], row["m_LogicType"], row["m_LogicID"][0], gate["m_LowLevel"]) != (
            0,
            12,
            logic,
            parameter,
            level,
        ) or [item for item in gate["m_PreMisIDOr"] if item > 0] != ([parent] if parent else []):
            raise ValueError(f"Different Global event requirement for {key}")
        rewards[key] = native_rewards(tables["MisBonus"][row["m_BonusID"]])
    heavenfall, void = pack["heavenfall_war"], pack["void_war"]
    briefing, alliance = missions[heavenfall["briefing"]], missions[void["alliance_intro"]]
    gate = gates[briefing["m_LimitID"]]
    arena, wolf = pack["battlefield"], pack["werewolf"]
    flag = tables["BattleFieldCopyScene"][arena["catalog_id"]]
    scene_rows = localized_rows(root, "SceneClass", {arena["scene"], wolf["scene"]}, ("CopySceneID",))
    for spec, mode, daily in ((arena, 13, -1), (wolf, 2, 57)):
        native = tables["CopyScene"][spec["copy_id"]]
        if (native["m_IsOpen"], native["m_EnterMode"], native["m_ActivenessIndex"]) != (1, mode, daily) or int(
            scene_rows[spec["scene"]]["CopySceneID"]
        ) != spec["copy_id"]:
            raise ValueError(f"Unexpected activity room {spec['scene']}")
    if (
        briefing["m_IsClientMis"] != 1
        or alliance["m_IsClientMis"] != 1
        or gate["m_LowLevel"] != 255
        or [key for key in gate["m_PreMisIDOr"] if key > 0] != [pack["report_parent"]]
        or [key for key in alliance["m_NextMisID"] if key > 0] != [void["mission_id"]]
        or (flag["m_BattleFieldType"], flag["m_SceneClassID"]) != (1, arena["scene"])
        or {heavenfall["mission_id"], void["mission_id"], wolf["mission_id"]} != NATIVE.keys()
    ):
        raise ValueError("The Global activity introductions or battlefield catalog changed")
    return rewards


def layouts(root, pack, contact):
    """Prepare native floor assets with checked local spawns and one banner."""
    arena, wolf, void = (pack[name] for name in ("battlefield", "werewolf", "void_war"))
    room, village, lobby = (
        episode_ground(root, arena["scene"], 2, -1, arena["spawn"]),
        episode_ground(root, wolf["scene"], 2, -1, wolf["spawn"]),
        episode_ground(root, void["lobby_scene"], 1, -1, void["lobby_spawn"]),
    )
    for layout in (room, village, lobby):
        layout.update(exit_to=contact.scene_class, exit_position=list(contact.area.position), environment_id=1)
    room["safe_point_fallback"] = room["spawn"]
    attr = localized_rows(root, "NpcAttr", {arena["flag_actor"]}, ("Level", "ForceId"))[arena["flag_actor"]]
    scene = parse_scene(room)
    marker = scene.ground.resolve_entry(tuple(arena["flag_position"]))
    if int(attr["ForceId"]) != 1 or not scene.accepts_entry_position(marker, scene.ground_profile):
        raise ValueError("The banner needs a native peaceful model and checked ground")
    room["npcs"].append(
        {
            "server_id": arena["flag_id"],
            "data_id": arena["flag_actor"],
            "position": list(marker),
            "force": 1,
            "level": int(attr["Level"]),
        }
    )
    spawns = {}
    for spec, layout in ((arena, room), (wolf, village)):
        scene = parse_scene(layout)
        points = [scene.ground.resolve_entry(tuple(point)) for point in spec["spawn_points"]]
        if len(set(points)) != len(points):
            raise ValueError("Match spawns must remain distinct after grounding")
        for point in points:
            if not scene.accepts_entry_position(point, scene.ground_profile):
                raise ValueError(f"Bad activity spawn for room {scene.class_id}")
            target = marker if spec is arena else scene.spawn
            route_to(scene, point, MissionArea(target, 1), dry_only=True)
        spawns[scene.class_id] = [list(point) for point in points]
    return (room, village, lobby), spawns


def quest_rows(pack, rewards, before, spawn_points):
    """Bind all three separate objectives to the existing native report contact."""
    old = before[pack["report_parent"]]
    contact = old.turn_in_npc
    if contact is None or contact.data_id != pack["report_actor"]:
        raise ValueError("Use the existing Heavenfall War tutor")
    npc = {"position": list(contact.area.position), "data_id": contact.data_id, "radius": contact.area.radius}
    out = []
    for name in ("heavenfall_war", "void_war", "werewolf"):
        spec = pack[name]
        key = spec["mission_id"]
        ground = spec if name == "werewolf" else pack["battlefield"]
        details = {
            "kind": name,
            "scene_class": ground["scene"],
            "players": spec["players"],
            "duration_seconds": ground["duration_seconds"],
            "strike_radius": ground["strike_radius"],
            "spawn_points": spawn_points[ground["scene"]],
        }
        if name == "werewolf":
            details["meeting_seconds"] = spec["meeting_seconds"]
        else:
            details.update(
                flag_actor=ground["flag_id"],
                capture_seconds=ground["capture_seconds"],
                target_score=ground["target_score"],
            )
        if name == "void_war":
            details["lobby_scene"] = spec["lobby_scene"]
        if name == "heavenfall_war":
            details["briefing"] = spec["briefing"]
        out.append(
            quest_row(
                key,
                contact.scene_class,
                npc,
                old.mission_id if name == "heavenfall_war" else None,
                rewards[key],
                {"activity_match": details},
                access={"min_level": NATIVE[key][2]},
            )
        )
    return out


@cache_route_searches()
def assemble(configs, pack, apk, schema, output):
    """Write one new world profile and verify that the rest of the catalog is unchanged."""
    if output in configs or output.exists():
        raise ValueError("Choose a distinct unused output path")
    launch, start, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    if output.is_relative_to(root):
        raise ValueError("Write new profiles outside the mounted resource tree")
    before = parse_missions(options["quest"])
    used = {scene.class_id for scene in (start, *options["extra_scenes"])}
    new = {pack["battlefield"]["scene"], pack["werewolf"]["scene"], pack["void_war"]["lobby_scene"]}
    if before.keys() & NATIVE.keys() or used & new or pack["report_parent"] not in before:
        raise ValueError("Use a profile with the original report and unused activity IDs")
    reward = verify_source(root, pack, apk, schema)
    world = relocate_document(configs[0], output.parent, arguments=launch)
    scenario = world["scenario"]
    profiles = scenario["profiles"]
    for option in ("guild_alliance_accept", "guild_alliance_propose"):
        if not launch.get(f"game_{option}"):
            scenario[option] = True
    rooms, spawn_points = layouts(root, pack, before[pack["report_parent"]].turn_in_npc)
    profiles["extra_scene"].extend(toml_values(list(rooms)))
    base = read_quest_profile(launch["game_quest"])
    profiles["quest"] = toml_values(place_followups(base, quest_rows(pack, reward, before, spawn_points), {}))
    with staged_toml(output, world) as stage:
        _, _, combined = load_profile([stage, *configs[1:]])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != NATIVE.keys() or any(after.get(key) != row for key, row in before.items()):
            raise ValueError("The activity world changed unrelated quests")
        if not (combined["guild_alliance_accept"] and combined["guild_alliance_propose"]):
            raise ValueError("Void War requires native guild alliance operations")
        if os.name == "nt":
            stage.rename(output)
        else:
            output.hardlink_to(stage)
    return {"base": len(before), "loaded": len(after), "added": sorted(NATIVE)}


@cache_catalog_reads()
def main(argv=None):
    """Assemble local multiplayer event rooms in an existing launch profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=PACK)
    for option in ("apk", "schema", "output"):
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
            )
        )
    )


if __name__ == "__main__":
    main()
