"""Prepare private map and combat layers for the Phoenix Vale acceptance route."""

import argparse
import json
from pathlib import Path
from time import time

import tomlkit
from attach_quest_defeats import staged_toml
from attach_quest_progression_levels import publish_profiles

from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.game.global_phoenix import DESTINATION, SOURCE

FLOOR = 212
TARGET = 80430001
REWARD = 2301
SCENE_REFERENCES = {"class_id", "exit_to", "scene", "enter_scene_on_turn_in"}
SCENE_REFERENCE_LISTS = {"party_floors", "cleared_scenes", "local_derivatives"}


def uses_floor(value):
    """Detect an existing use of the reserved floor in authored map references.

    Args:
        value: Map, combat or quest configuration fragment.

    Returns:
        Whether a map reference in the fragment uses the new floor's class.
    """
    if isinstance(value, dict):
        return any(
            ((key in SCENE_REFERENCES or key.endswith(("_scene", "scene_class", "scene_id"))) and entry == FLOOR)
            or (key in SCENE_REFERENCE_LISTS and isinstance(entry, list) and FLOOR in entry)
            or (key == "recovery_points" and isinstance(entry, dict) and str(FLOOR) in entry)
            or uses_floor(entry)
            for key, entry in value.items()
        )
    return isinstance(value, list) and any(map(uses_floor, value))


def uses_linked_floor(document, owner):
    """Check floor references in a launch layer and its authored profile files.

    Args:
        document: Parsed launch layer including embedded settings.
        owner: Layer path used to resolve references to profile files.

    Returns:
        Whether any authored settings already use the prospective floor.
    """
    if uses_floor(document):
        return True
    scenario = document.get("scenario", {})
    profiles = scenario.get("profiles", {})
    rule_files = scenario.get("inputs", {}).get("mission_rules")
    for profile in (*profiles.values(), rule_files):
        entries = profile if isinstance(profile, list) else (profile,)
        for entry in entries:
            if isinstance(entry, str) and uses_floor(read_profile_document(owner.parent / entry)):
                return True
    return False


def relocate_paths(document, owner):
    """Keep authored paths relative to their original file after copying the layer.

    Args:
        document: Editable TOML document to copy into the acceptance directory.
        owner: Original location used to interpret path references.
    """

    def absolute(value):
        """Resolve one profile reference or a list of profile references."""
        return (
            [absolute(entry) for entry in value] if isinstance(value, list) else str((owner.parent / value).resolve())
        )

    server = document.get("server", {})
    for key in {"database", "cdn_root"} & server.keys():
        server[key] = absolute(server[key])
    scenario = document["scenario"]
    for key, value in scenario.get("inputs", {}).items():
        scenario["inputs"][key] = absolute(value)
    for key, value in scenario["profiles"].items():
        if isinstance(value, str) or (key == "quest" and all(isinstance(row, str) for row in value)):
            scenario["profiles"][key] = absolute(value)
            continue
        if key in {"scene", "extra_scene", "home_scene"}:
            rows = value if key == "extra_scene" else [value]
            for index, row in enumerate(rows):
                if isinstance(row, str):
                    rows[index] = absolute(row)
                else:
                    for field in ("ground_poles", "ground_mesh"):
                        if field in row and not isinstance(row[field], dict):
                            row[field] = absolute(row[field])
        if key == "bigworld_chat" and isinstance(value.get("relay_directory"), str):
            value["relay_directory"] = absolute(value["relay_directory"])


def prepare(world, combat, output_dir, *, deadline, support=()):
    """Write new launch layers with the authored Phoenix objective and second floor.

    Args:
        world: World TOML with the ordinary Phoenix admission on map 6.
        combat: Combat TOML supplying the base attacks and targets.
        output_dir: Existing private directory for both generated TOML files.
        deadline: Absolute Unix second at which the acceptance rooms expire.
        support: Existing launch layers needed to validate the combined settings.

    Returns:
        Paths to the generated maps and combat documents.

    Raises:
        ValueError: A map, actor, terrain or route overlaps the existing world.
        OSError: An input cannot be read or an output cannot be created.
    """
    maps = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
    battle = tomlkit.parse(combat.read_text(encoding="utf-8-sig"))
    layers = {world: maps, combat: battle, **{path: read_profile_document(path) for path in support}}
    for path, layer in layers.items():
        if uses_linked_floor(layer, path):
            raise ValueError(f"Scene {FLOOR} is already used by {path}")
    relocate_paths(maps, world)
    relocate_paths(battle, combat)
    extra = maps["scenario"]["profiles"]["extra_scene"]
    scenes = {row["class_id"]: row for row in extra if isinstance(row, dict)}
    source, room = scenes[SOURCE], scenes[DESTINATION]
    targets = battle["scenario"]["profiles"]["combat"]["targets"]
    if (
        not source.get("phoenix_readiness")
        or source.get("party_instance_size") != 3
        or source.get("party_floors")
        or source.get("phoenix_admission_roles")
        or room.get("exit_to") != SOURCE
        or any(room.get(key) for key in ("npcs", "copy_progress", "copy_deadline", "copy_reward"))
        or any(row["scene_class"] == DESTINATION or row["server_id"] == TARGET for row in targets)
        or any(actor["server_id"] == TARGET for scene in scenes.values() for actor in scene.get("npcs", ()))
    ):
        raise ValueError("The world must provide an unused Phoenix Vale room and live three-member admission")
    source["party_floors"] = [FLOOR]
    room.update(
        {
            "copy_progress": True,
            "copy_deadline": deadline,
            "copy_reward": {
                "role_ids": "participants",
                "item_id": REWARD,
                "quantity": 1,
                "grant_on_clear": True,
            },
            "npcs": [
                {
                    "server_id": TARGET,
                    "data_id": 4001,
                    "position": [40.09, 300.01, 30.66],
                    "level": 15,
                    "force": 3,
                }
            ],
        }
    )
    terrain = {key: room[key] for key in ("ground_poles", "ground_mesh") if key in room}
    if not terrain:
        raise ValueError("A Phoenix Vale terrain file is required")
    extra.append(
        {
            "class_id": FLOOR,
            "spawn": room["spawn"],
            "exit_to": SOURCE,
            "require_ground_contact": True,
            "safe_point_fallback": room["spawn"],
            **terrain,
        }
    )
    targets.append(
        {
            "scene_class": DESTINATION,
            "server_id": TARGET,
            "hp": 40,
            "shared_respawn_ms": 86_400_000,
        }
    )
    result = (
        output_dir / "group-visit-maps.toml",
        output_dir / "group-visit-combat.toml",
    )
    with (
        staged_toml(result[0], maps) as first,
        staged_toml(result[1], battle) as second,
    ):
        ConfigFiles.load((first, second, *support))
        publish_profiles(zip((first, second), result, strict=True))
    return result


def main(argv=None):
    """Compile the group acceptance files and report all ordered launch layers.

    Args:
        argv: Optional command line arguments for an isolated invocation.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("world", "combat", "output-dir"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument(
        "--support",
        type=Path,
        action="append",
        default=[],
        help="Unchanged support TOML, repeatable.",
    )
    parser.add_argument(
        "--deadline-seconds",
        type=int,
        default=1800,
        help="Time until the authored expiry cutoff.",
    )
    args = parser.parse_args(argv)
    if args.deadline_seconds <= 0:
        parser.error("--deadline-seconds must be positive")
    directory = args.output_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    deadline = int(time()) + args.deadline_seconds
    support = [path.resolve() for path in args.support]
    maps, battle = prepare(
        args.world.resolve(),
        args.combat.resolve(),
        directory,
        deadline=deadline,
        support=support,
    )
    print(json.dumps({"world": maps, "combat": battle, "support": support, "deadline": deadline}, default=str))


if __name__ == "__main__":
    main()
