"""Attach a solo training fight and the four local professional reports."""

import argparse
import json
import os
import tomllib
from dataclasses import replace
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from pwm.config.documents import ConfigFiles
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions


def episode(policy, scene, missions):
    """Build the fight, waypoint actors and reports after validating the dry route.

    Args:
        policy: Authored fight and class branches.
        scene: Mounted public scene with a checked ground model.
        missions: Existing mission rules by ID.

    Returns:
        Prepared missions, actors and combat target.

    Raises:
        ValueError: The episode would replace a mission or add an invalid actor.
    """
    report = missions[policy["previous_report"]].turn_in_npc
    trainer = missions[policy["training_contact_mission"]].turn_in_npc
    if not scene.supports_public_return or any(
        npc.scene_class != scene.class_id for npc in (report, trainer)
    ):
        raise ValueError(
            "Training and reports require mounted contacts in one public scene"
        )
    book = policy["battle"]
    stop = policy["stop"]
    target_position = scene.ground.resolve_entry(tuple(book["opponent_position"]))
    stop_position = scene.ground.resolve_entry(tuple(stop["position"]))
    opponent = SceneNpc(
        book["opponent_server_id"], book["opponent_id"], target_position, 1, 2
    )
    contact = SceneNpc(stop["server_id"], stop["data_id"], stop_position, 1, 1)
    if {opponent.server_id, contact.server_id}.intersection(
        npc.server_id for npc in scene.npcs
    ):
        raise ValueError("Onward episode cannot replace a mounted actor")
    waypoint = MissionArea(stop_position, stop["radius"])
    with cache_route_searches():
        route_to(
            scene,
            report.area.position,
            MissionArea(target_position, 2.0),
            dry_only=True,
        )
        route_to(scene, target_position, trainer.area, dry_only=True)
        route_to(scene, trainer.area.position, waypoint, dry_only=True)
        route_to(scene, waypoint.position, report.area, dry_only=True)

    def npc_binding(npc):
        """Reuse a mounted contact's exact mission position and radius."""
        return {
            "data_id": npc.data_id,
            "position": list(npc.area.position),
            "radius": npc.area.radius,
        }

    mid = book["mission_id"]
    reports = policy["reports"]
    professions = [branch["profession"] for branch in reports]
    ids = {mid, *(branch["id"] for branch in reports)}
    if (
        len(ids) != len(reports) + 1
        or len(professions) != len(set(professions))
        or ids.intersection(missions)
    ):
        raise ValueError("Onward episode requires distinct new quests and professions")
    battle = {
        "mission_id": mid,
        "scene_class": scene.class_id,
        "prerequisite_id": policy["previous_report"],
        "npc": npc_binding(report),
        "turn_in_npc": npc_binding(trainer),
        "access": {"professions": professions},
        "experience": book["experience"],
        "silver": book["silver"],
        "action": {
            "loot": {
                "npc_data_id": opponent.data_id,
                "count": 1,
                "per_defeat": 1,
                "personal_targets": True,
            }
        },
    }
    branches = [
        {
            "mission_id": branch["id"],
            "scene_class": scene.class_id,
            "prerequisite_id": mid,
            "npc": npc_binding(trainer),
            "turn_in_npc": npc_binding(report),
            "access": {"professions": [branch["profession"]]},
            "excluded_missions": branch["excluded"],
            "experience": 1,
            "silver": 2,
            "action": {
                "speak": True,
                "visit_before_speech": {
                    "position": list(waypoint.position),
                    "radius": waypoint.radius,
                },
            },
        }
        for branch in reports
    ]
    return (
        [battle, *branches],
        {scene.class_id: [opponent, contact]},
        {
            "scene_class": scene.class_id,
            "server_id": opponent.server_id,
            "hp": book["hp"],
            "requires_mission": mid,
        },
    )


def attach(config, pack, output, combat_output):
    """Write new map and combat companions using the mounted world configuration.

    Args:
        config: Existing launch files in order, starting with the map.
        pack: Onward episode TOML.
        output: New map companion.
        combat_output: New combat companion.

    Returns:
        Added quest IDs and the preserved base mission count.

    Raises:
        ValueError: An output path, fight or mounted rule is invalid.
    """
    owner = config[0]
    combat_owner = ConfigFiles.load(config).owners[COMBAT_OWNER]
    if (
        owner == combat_owner
        or output == combat_output
        or output.exists()
        or combat_output.exists()
        or output.parent != owner.parent
        or combat_output.parent != combat_owner.parent
    ):
        raise ValueError(
            "Write distinct new companions beside their respective source files"
        )
    with pack.open("rb") as file:
        policy = tomllib.load(file)
    _, primary, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    old_missions = parse_missions(options["quest"])
    rows, actors, target = episode(policy, scenes[policy["scene_class"]], old_missions)
    world_map = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    append_scene_actors(world_map, actors.copy())
    world_map["scenario"]["profiles"]["quest"].extend(toml_values(rows))
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"].append(target)
    missions = parse_missions([*options["quest"], *rows])
    staged_scenes = scenes | {
        key: replace(scenes[key], npcs=(*scenes[key].npcs, *new))
        for key, new in actors.items()
    }
    parse_combat(
        combat_profile.unwrap() | {"targets": [target]}, staged_scenes, missions
    )
    with (
        staged_toml(owner, world_map) as map_file,
        staged_toml(combat_owner, combat) as combat_file,
    ):
        if os.name == "nt":
            combat_file.rename(combat_output)
        else:
            combat_output.hardlink_to(combat_file)
        try:
            if os.name == "nt":
                map_file.rename(output)
            else:
                output.hardlink_to(map_file)
        except BaseException:
            combat_output.unlink()
            raise
    return {
        "previous": len(old_missions),
        "loaded": len(missions),
        "added": [row["mission_id"] for row in rows],
    }


def main():
    """Assemble separate map and combat companions from named inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for argument in ("pack", "output", "combat-output"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                args.pack.resolve(),
                args.output.resolve(),
                args.combat_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
