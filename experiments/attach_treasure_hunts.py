"""Attach an authored, repeatable treasure hunt pool to mounted terrain."""

import argparse
import json
import tomllib
from contextlib import ExitStack
from itertools import product
from math import dist
from pathlib import Path

import tomlkit
from attach_mentor_crafts import add_workshop_supplies
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import attach_quests, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.scene_sources import terrain_file_index
from pwm.game.global_combat import parse_combat
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import parse_missions
from pwm.game.global_shop import parse_shop

PROFILES = ("scenario", "profiles")
PORTAL_BASE = 64000000
ACTOR_BASE = 64500000


def grounded(scene, position, radius):
    """Select a checked floor near an externally verified encounter entrance.

    Args:
        scene: Public terrain that the private room reuses.
        position: Local catalog hint for the entrance or room spawn.
        radius: Maximum distance for an authored floor correction.

    Returns:
        The closest supported unconditional point within the radius.

    Raises:
        ValueError: The requested neighborhood has no usable floor.
    """
    x, _, z = position
    offsets = [step / 2 for step in range(-int(radius * 2), int(radius * 2) + 1)]
    candidates = [
        (px, height, pz)
        for dx, dz in product(offsets, repeat=2)
        for px, pz in ((x + dx, z + dz),)
        for height in scene.ground.surfaces_at(px, pz)
        if dist(position, (px, height, pz)) <= radius
    ]
    for candidate in sorted(candidates, key=lambda point: dist(point, position)):
        try:
            point = scene.ground.resolve_entry(candidate)
        except ValueError:
            continue
        if scene.accepts_move(point, point):
            return list(point)
    raise ValueError(f"Scene {scene.class_id} has no supported position near {position}")


def build_encounters(policy, scenes):
    """Create one grounded portal per entrance and one private target per mission."""
    zones = {row["scene_class"]: row for row in policy["zones"]}
    portals, opponents, tasks, combat = {}, {}, [], []
    professions = sorted({job for scene in scenes.values() for job in scene.start_professions})
    target_points = {
        source: grounded(scenes[source], scenes[source].spawn, 2)
        for source in zones
    }
    for encounter in policy["encounters"]:
        key, source = encounter["mission_id"], encounter["scene_class"]
        room = zones[source]["copy_scene"]
        contact_key = source, encounter["portal_npc"]
        point = grounded(scenes[source], encounter.get("local_portal", encounter["portal_position"]), policy["portal_radius"])
        actor = {
            "server_id": PORTAL_BASE + encounter["action_code"],
            "data_id": encounter["portal_npc"],
            "position": point,
            "force": 1,
            "level": policy["min_level"],
        }
        if portals.setdefault(contact_key, actor) != actor:
            raise ValueError(f"Conflicting treasure entrances for NPC {encounter['portal_npc']} in scene {source}")
        npc = {"data_id": actor["data_id"], "position": point, "radius": policy["portal_radius"]}
        opponent = {
            "server_id": ACTOR_BASE + key,
            "data_id": encounter["opponent"],
            "position": target_points[source],
            "force": 2,
            "level": policy["min_level"],
        }
        opponents.setdefault(room, []).append(opponent)
        combat.append({
            "scene_class": room, "server_id": opponent["server_id"], "hp": policy["health"], "requires_mission": key
        })
        tasks.append({
            "mission_id": key,
            "scene_class": source,
            "prerequisite_id": None,
            "npc": npc,
            "turn_in_npc": npc,
            "repeat_daily": True,
            "experience": policy["experience"],
            "silver": policy["silver"],
            "access": {"min_level": policy["min_level"]},
            "action": {"copy_scene": {
                "scene_class": room,
                "min_level": policy["min_level"],
                "professions": professions,
                "excluded_missions": [],
                "defeat_targets": [opponent["server_id"]],
                "return_position": point,
            }},
        })
    return tasks, portals, opponents, combat


def add_hunt_scenes(document, root, scenes, policy, portals, opponents):
    """Add personal rooms and preserve each public scene's mounted terrain and actors."""
    profiles = document["scenario"]["profiles"]
    entries = [profiles["scene"], *profiles.get("extra_scene", ())]
    authored = {entry["class_id"]: entry for entry in entries if isinstance(entry, dict)}
    catalog = localized_rows(root, "SceneClass", {zone["scene_class"] for zone in policy["zones"]}, ("ScenePolesInfo",))
    files = terrain_file_index(root / "SubResPackage/Map")
    for zone in policy["zones"]:
        key, copy = zone["scene_class"], zone["copy_scene"]
        source = scenes[key]
        entry = authored.get(key)
        if entry is None:
            (terrain,) = files.get(Path(catalog[key]["ScenePolesInfo"]).name.casefold(), ())
            entry = {
                "class_id": key,
                "spawn": list(source.spawn),
                "ground_poles": str(terrain),
                "require_ground_contact": True,
            }
            profiles["extra_scene"].append(entry)
            entry = profiles["extra_scene"][-1]
        if copy in scenes or "ground_poles" not in entry:
            raise ValueError(f"Treasure room {copy} overlaps an existing scene or lacks a mounted terrain source")
        existing = list(entry.get("npcs", ()))
        ids = {actor["data_id"] for actor in existing}
        additions = [actor for (scene, npc), actor in portals.items() if scene == key and npc not in ids]
        for (scene, npc), actor in portals.items():
            if scene != key or npc not in ids:
                continue
            if not any(row["data_id"] == npc and row["position"] == actor["position"] for row in existing):
                raise ValueError(f"Existing NPC {npc} disagrees with the verified treasure entrance in scene {key}")
        entry["npcs"] = [*existing, *additions]
        room = {
            "class_id": copy,
            "spawn": list(source.spawn),
            "safe_point_fallback": list(source.spawn),
            "require_ground_contact": True,
            "personal_copy": True,
            "exit_to": key,
            "ground_poles": entry["ground_poles"],
            "npcs": opponents[copy],
        }
        if "ground_mesh" in entry:
            room["ground_mesh"] = entry["ground_mesh"]
        profiles["extra_scene"].append(room)


def hunt_maps(policy):
    """Select the real map and its eligible authored encounters for each circuit."""
    return [
        {
            "item_id": zone["map_id"],
            "scene_class": zone["dig_scene"],
            "position": zone["dig_position"],
            "radius": policy["dig_radius"],
            "min_level": policy["min_level"],
            "silver": 0,
            "hunts": {
                str(row["mission_id"]): row["action_code"]
                for row in policy["encounters"]
                if row["scene_class"] == zone["scene_class"]
            },
        }
        for zone in policy["zones"]
    ]


def write_toml(path, content, cleanup):
    """Write a new sibling profile and discard partial output after validation errors."""
    with path.open("x", encoding="utf-8") as stream:
        cleanup.callback(path.unlink)
        stream.write(tomlkit.dumps(content))


@cache_catalog_reads()
def attach_treasure_hunts(config, policy, output, combat_output, bag_output):
    """Validate and mount the treasure hunt pool, preserving all prior launch layers."""
    owner, *extras = config
    loaded = ConfigFiles.load(config)
    combat_owner = loaded.owners.get((*PROFILES, "combat", "targets"))
    output_paths = (output, combat_output, bag_output)
    if len(set(output_paths)) != len(output_paths) or any(path.exists() for path in output_paths):
        raise ValueError("Outputs must be fresh distinct files")
    if (
        combat_owner is None or combat_owner == owner
        or any(loaded.owners.get((*PROFILES, section)) != owner for section in ("quest", "bag"))
        or output.parent != owner.parent or bag_output.parent != owner.parent or combat_output.parent != combat_owner.parent
    ):
        raise ValueError("Pass the quest and bag owner first and use sibling output files")
    settings, start, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    root = Path(settings["game_profession_cdn_root"])
    tasks, portals, opponents, targets = build_encounters(policy, scenes)
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profile = world["scenario"]["profiles"]
    bag = tomlkit.parse((owner.parent / profile["bag"]).read_text(encoding="utf-8-sig"))
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    add_hunt_scenes(world, root, scenes, policy, portals, opponents)
    add_workshop_supplies(world, bag, policy)
    profile["bag"] = bag_output.name
    world["game"]["treasure_maps"] = [
        *(row.model_dump() for row in loaded.model.game.treasure_maps), *hunt_maps(policy)
    ]
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    layers = [combat_output if path == combat_owner else path for path in extras]
    with ExitStack() as cleanup:
        write_toml(bag_output, bag, cleanup)
        write_toml(combat_output, combat, cleanup)
        with staged_toml(owner, world) as staging:
            report = attach_quests(
                [staging.resolve(), *layers], output, lambda scenes: tasks,
                "Includes authored daily treasure hunts with owned-map admission.",
            )
        cleanup.callback(output.unlink)
        _, start, combined = load_profile([output, *layers])
        new_scenes = {scene.class_id: scene for scene in (start, *combined["extra_scenes"])}

        parse_combat(combined["combat"], new_scenes, parse_missions(combined["quest"]), loot=loaded.model.loot)
        merged = ConfigFiles.load([output, *layers]).model
        parse_shop(combined["shop"], parse_bag(combined["bag"]), offers=merged.economy.shop)
        cleanup.pop_all()
    return report | {"maps": [row["map_id"] for row in policy["zones"]], "copies": sorted(opponents)}


def main():
    """Compile the treasure hunt pool from checked local world inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    print(json.dumps(attach_treasure_hunts(
        [path.resolve() for path in args.config], policy, args.output.resolve(),
        args.combat_output.resolve(), args.bag_output.resolve(),
    )))


if __name__ == "__main__":
    main()
