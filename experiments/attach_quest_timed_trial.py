"""Compile an authored wait, physical preparation and personal trial."""

import argparse
import json
import tomllib
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions, register_copy_route
from pwm.game.navigation import wire_height


def build_sequence(policy, scene, parent, guide, opponent):
    """Verify the public and trial approaches before compiling the three objectives.

    Args:
        policy: Contacts, timing, preparation site and opponent definitions.
        scene: Mounted public scene sharing the trial's ground resource.
        parent: Existing public mission that precedes the wait.
        guide: Mounted public contact to use for all three reports.
        opponent: Authored actor in the new personal copy.

    Returns:
        Three native mission rows in their acceptance order.

    Raises:
        ValueError: A contact, class or preparation site is unsuitable.
    """
    if (
        not scene.supports_public_return
        or not scene.require_ground_contact
        or not set(policy["professions"]) <= set(scene.start_professions)
        or parent.turn_in_npc is None
        or parent.turn_in_npc.area is None
        or parent.turn_in_npc.scene_class != scene.class_id
    ):
        raise ValueError("The trial requires a local report and starting professions with public access")
    radius = policy["contact"]["radius"]
    guide_point = contact_point(scene, parent.turn_in_npc.area.position, guide, radius)
    prep = policy["preparation"]
    point = tuple(map(wire_height, scene.ground.resolve_entry(prep["position"], recovery=True)))
    if dist(point, guide.position) <= radius + prep["radius"]:
        raise ValueError("Preparation requires a distinct nearby site")
    path = route_to(scene, guide_point, MissionArea(point, prep["radius"]), require_step=True, dry_only=True)
    contact_point(scene, path[-1], guide, radius)
    route_to(scene, guide.position, MissionArea(opponent.position, 2), require_step=True, dry_only=True)
    contact = {"data_id": guide.data_id, "position": list(guide.position), "radius": radius}
    wait, trial = policy["wait"], policy["trial"]
    return [
        {
            "mission_id": rule["mission_id"],
            "scene_class": scene.class_id,
            "npc": contact,
            "turn_in_npc": contact,
            "prerequisite_id": prerequisite,
            "access": {"professions": policy["professions"]},
            "experience": rule["experience"],
            "silver": rule["silver"],
            "action": action,
        }
        for rule, prerequisite, action in (
            (wait, parent.mission_id, {"countdown_seconds": wait["seconds"]}),
            (
                prep,
                wait["mission_id"],
                {"position": list(point), "radius": prep["radius"], "requires_interaction": True},
            ),
            (
                trial,
                prep["mission_id"],
                {
                    "copy_scene": {
                        "scene_class": policy["copy_class"],
                        "min_level": 1,
                        "professions": policy["professions"],
                        "excluded_missions": [],
                        "defeat_targets": [opponent.server_id],
                        "return_position": list(guide.position),
                    }
                },
            ),
        )
    ]


def attach_timed_trial(config, policy, output, combat_output):
    """Write new map and combat documents for a mounted personal trial.

    Args:
        config: Existing launch configuration starting with the map owner.
        policy: Author rules with the public contact and private trial.
        output: New map and quest document beside the original map.
        combat_output: New combat document beside the original combat profile.

    Returns:
        Counts of the base and newly mounted quests.

    Raises:
        ValueError: The launch sources, placement or generated quest are incompatible.
    """
    owner = config[0]
    combat_owner = ConfigFiles.load(config).owners[COMBAT_OWNER]
    if owner == combat_owner or output.parent != owner.parent or combat_output.parent != combat_owner.parent:
        raise ValueError("Map and combat outputs must stay beside their distinct owners")
    if output == combat_output or output.exists() or combat_output.exists():
        raise ValueError("Use two distinct new output paths")
    _, primary, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    source, copy_id = policy["source_class"], policy["copy_class"]
    scene = scenes[source]
    if copy_id in scenes:
        raise ValueError("The personal trial needs an unused room")
    quests = parse_missions(options["quest"])
    contact = policy["contact"]
    monster = policy["trial"]["actor"]
    if {contact["server_id"], monster["server_id"]} & {npc.server_id for area in scenes.values() for npc in area.npcs}:
        raise ValueError("The authored guide or opponent overlaps an existing actor")
    guide = SceneNpc(
        contact["server_id"], contact["data_id"], scene.ground.resolve_entry(contact["position"]), contact["level"], 1
    )
    actor = SceneNpc(
        monster["server_id"], monster["data_id"], scene.ground.resolve_entry(monster["position"]), monster["level"], 3
    )
    with cache_route_searches():
        rows = build_sequence(policy, scene, quests[policy["prerequisite_id"]], guide, actor)
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rooms = world["scenario"]["profiles"]["extra_scene"]
    source_room = next(room for room in rooms if isinstance(room, dict) and room["class_id"] == source)
    rooms.append(
        {
            "class_id": copy_id,
            "exit_to": source,
            "spawn": list(guide.position),
            "ground_poles": source_room["ground_poles"],
            "require_ground_contact": True,
            "move_speed": scene.move_speed,
            "personal_copy": True,
        }
    )
    append_scene_actors(world, {source: [guide], copy_id: [actor]})
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"].append(
        {
            "scene_class": copy_id,
            "server_id": actor.server_id,
            "hp": monster["hp"],
            "requires_mission": rows[-1]["mission_id"],
        }
    )
    with staged_toml(owner, world) as map_temp:
        created = False
        try:
            with combat_output.open("xb") as stream:
                created = True
                stream.write(tomlkit.dumps(combat).encode("utf-8"))
            mapped = {owner: map_temp, combat_owner: combat_output}
            edited = [mapped.get(path, path) for path in config]

            def build(staged_scenes, previous):
                """Validate the new personal room and keep all existing quest rules."""
                if quests != previous:
                    raise ValueError("The prepared map changed an existing mission")
                new = {row["mission_id"]: parse_mission(row, None) for row in rows}
                register_copy_route(new[rows[-1]["mission_id"]], staged_scenes, {}, {})
                parse_combat(combat_profile.unwrap(), staged_scenes, previous | new)
                return rows

            return attach_quests(
                edited, output, build, "Includes the authored timed personal trial.", with_previous=True
            )
        except BaseException:
            if created:
                combat_output.unlink(missing_ok=True)
            raise


def main():
    """Load a trial pack and write two separate launch companions."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    for name in ("pack", "output", "combat-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    with cache_catalog_reads():
        result = attach_timed_trial(
            [path.resolve() for path in args.config], policy, args.output.resolve(), args.combat_output.resolve()
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
