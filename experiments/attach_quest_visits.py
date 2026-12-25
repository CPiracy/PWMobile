"""Compile private, on-foot visits with a checked report in the public scene."""

import argparse
import json
import tomllib
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import attach_refinement_followups, staged_toml
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows
from pwm.config.mission_destinations import mounted_ground
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionArea, parse_missions

CONTACT_RADIUS = 0.8


@cache_catalog_reads()
def attach_visits(config, policy, output):
    """Append dedicated visit scenes and quests without replacing existing rules."""
    owner, *extras = config
    quest_field = ("scenario", "profiles", "quest")
    if output in config or output.parent != owner.parent or ConfigFiles.load(config).owners.get(quest_field) != owner:
        raise ValueError("Pass the quest owner first and choose a new output beside it")
    if output.exists():
        raise FileExistsError(output)
    settings, primary, options = load_profile(config)
    previous = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    rooms = profiles.setdefault("extra_scene", [])
    sources = {
        profile["class_id"]: profile for profile in (profiles["scene"], *rooms)
        if isinstance(profile, dict)
    }
    models = options.get("creation_models")
    if not models:
        raise ValueError("The visit requires mounted professions")
    professions = sorted({job for job, _ in models})
    visits = []
    links = {}
    with cache_route_searches():
        for rule in policy["visits"]:
            source = scenes[rule["source_scene"]]
            room_id = rule["room_scene"]
            parent_id = rule["prerequisite_id"]
            terrain = sources.get(source.class_id, {}).get("ground_poles")
            ground = source.ground
            if rule.get("catalog_terrain"):
                root = Path(settings["game_profession_cdn_root"])
                terrain_row = localized_rows(root, "SceneClass", {room_id}, ("ScenePolesInfo",))[room_id]
                path, ground = mounted_ground(root, terrain_row, room_id)
                terrain = path.as_posix()
            if room_id in scenes or parent_id not in previous or not source.supports_public_return or not terrain:
                raise ValueError(f"Visit {rule['id']} needs a new room, a public source and a mounted prerequisite")
            receiver = next(npc for npc in source.npcs if npc.server_id == rule["contact"] and npc.force == 1)
            report_position = contact_point(source, source.spawn, receiver, CONTACT_RADIUS)
            spawn, objective = (ground.resolve_entry(tuple(rule[key])) for key in ("spawn", "objective"))
            room = Scene(
                room_id, spawn, ground=ground, require_ground_contact=True, exit_to=source.class_id,
                environment_id=-1, move_speed=rule["move_speed"],
            )
            route_to(room, spawn, MissionArea(objective, CONTACT_RADIUS), require_step=True, dry_only=True)
            scenes[room_id] = room
            rooms.append({
                "class_id": room_id,
                "spawn": list(spawn),
                "safe_point_fallback": list(spawn),
                "ground_poles": terrain,
                "require_ground_contact": True,
                "exit_to": source.class_id,
                "environment_id": -1,
                "move_speed": rule["move_speed"],
            })
            contact = {"data_id": receiver.data_id, "position": list(receiver.position), "radius": CONTACT_RADIUS}
            copy = {
                "scene_class": room_id,
                "min_level": rule["min_level"],
                "excluded_missions": [],
                "professions": professions,
                "enter_on_accept": False,
                "return_position": list(report_position),
                "events": [{"interaction": {"position": list(objective), "radius": CONTACT_RADIUS}}],
            }
            automatic = rule.get("auto_accept", False)
            if automatic:
                if parent_id in links:
                    raise ValueError(f"Visit {rule['id']} requires an exclusive preceding report")
                links[parent_id] = rule["id"]
                copy["entry_area"] = {"position": contact["position"], "radius": CONTACT_RADIUS}
            visits.append({
                "mission_id": rule["id"],
                "scene_class": source.class_id,
                "npc": None if automatic else contact,
                "turn_in_npc": contact,
                "prerequisite_id": parent_id,
                "experience": rule["experience"],
                "silver": rule["silver"],
                "action": {"copy_scene": copy},
            })
    if refinements := policy.get("refinements"):
        attach_refinement_followups(refinements, visits, previous, scenes, options["bag"], creation_models=models)

    def build(_):
        """Return the checked visits for the shared quest loader."""
        return visits

    with staged_toml(owner, document) as stage:
        return attach_quests([stage, *extras], output, build, "Includes authored private walking visits.", visit_links=links)


def main():
    """Assemble the requested visits beside the mounted world profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    policy = tomllib.loads(args.pack.read_text(encoding="utf-8-sig"))
    print(json.dumps(attach_visits([path.resolve() for path in args.config], policy, args.output.resolve())))


if __name__ == "__main__":
    main()
