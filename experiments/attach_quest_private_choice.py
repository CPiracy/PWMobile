"""Compile an authored private journey, exclusive choice and personal challenge."""

import argparse
import json
import tomllib
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions, validate_arrival_scene


def episode(policy, scene, parent, guide, opponent):
    """Verify dry access and build the six native mission rows.

    Args:
        policy: Public contact, private destination and ordered branch rules.
        scene: Mounted public ground shared with the private journey.
        parent: Existing public objective granting access to the journey.
        guide: Guide at the source and return point.
        opponent: Personal combat target after both branches converge.

    Returns:
        Configuration rows in prerequisite order.

    Raises:
        ValueError: A contact or admission route is incompatible.
    """
    report = parent.turn_in_npc
    radius = policy["contact_radius"]
    if (
        not scene.supports_public_return
        or not scene.require_ground_contact
        or not set(policy["professions"]) <= set(scene.start_professions)
        or report is None
        or report.area is None
        or report.scene_class != scene.class_id
    ):
        raise ValueError("The episode needs a public guide and a local predecessor")
    contact_point(scene, report.area.position, guide, radius)
    route_to(scene, guide.position, MissionArea(opponent.position, 2), require_step=True, dry_only=True)
    route_to(scene, opponent.position, MissionArea(guide.position, radius), require_step=True, dry_only=True)

    def contact(actor):
        """Encode a mounted report contact."""
        return {"data_id": actor.data_id, "position": list(actor.position), "radius": radius}

    def row(rule, action, prerequisite, *, npc=guide, **options):
        """Encode one authored step, with an explicit acceptance contact when needed."""
        return {
            "mission_id": rule["mission_id"],
            "scene_class": scene.class_id,
            "npc": contact(npc) if npc is not None else None,
            "turn_in_npc": contact(guide),
            **prerequisite,
            "action": action,
            "experience": rule["experience"],
            "silver": rule["silver"],
            **options,
        }

    journey, decision, challenge, recap = (policy[key] for key in ("journey", "decision", "challenge", "report"))
    branches = policy["branches"]
    left_id, right_id = (branch["mission_id"] for branch in branches)
    return [
        row(
            journey,
            {"arrival_scene": policy["private_class"]},
            {"prerequisite_id": parent.mission_id},
            turn_in_on_return=True,
            access={"professions": policy["professions"]},
        ),
        row(
            decision,
            {"choose_branch": {"left_mission_id": left_id, "right_mission_id": right_id}},
            {"prerequisite_id": journey["mission_id"]},
        ),
        *(
            row(
                branch,
                {"speak": True},
                {"prerequisite_id": decision["mission_id"]},
                npc=None,
                choice_prerequisite=decision["mission_id"],
            )
            for branch in branches
        ),
        row(
            challenge,
            {"loot": {"npc_data_id": opponent.data_id, "count": 1, "per_defeat": 1, "personal_targets": True}},
            {"prerequisite_any_of": [left_id, right_id]},
        ),
        row(recap, {"speak": True}, {"prerequisite_id": challenge["mission_id"]}),
    ]


def attach_private_choice(config, policy, output, combat_output):
    """Write new map and combat profiles after validating the mounted episode."""
    owner = config[0]
    combat_owner = ConfigFiles.load(config).owners[COMBAT_OWNER]
    if owner == combat_owner or output.parent != owner.parent or combat_output.parent != combat_owner.parent:
        raise ValueError("Map and combat outputs must stay beside their distinct owners")
    if output == combat_output or output.exists() or combat_output.exists():
        raise ValueError("Use two distinct new output paths")
    _, primary, options = load_profile(config)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    source, destination = policy["source_class"], policy["private_class"]
    if destination in scenes:
        raise ValueError("The journey requires an unused private scene")
    scene = scenes[source]
    existing = parse_missions(options["quest"])

    def actor(spec, force):
        """Place an authored scene actor on the mounted ground."""
        position = scene.ground.resolve_entry(spec["position"], recovery=True)
        return SceneNpc(spec["server_id"], spec["data_id"], position, spec["level"], force)

    guide = actor(policy["guide"], 1)
    monster = policy["challenge"]["opponent"]
    opponent = actor(monster, 2)
    actors = [guide, opponent]
    ids = {npc.server_id for npc in actors}
    if len(actors) != len(ids) or ids & {npc.server_id for area in scenes.values() for npc in area.npcs}:
        raise ValueError("An episode actor overlaps an existing actor")
    arrival = scene.ground.resolve_entry(policy["journey"]["position"], recovery=True)
    with cache_route_searches():
        rows = episode(policy, scene, existing[policy["prerequisite_id"]], guide, opponent)
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rooms = world["scenario"]["profiles"]["extra_scene"]
    source_room = next(room for room in rooms if isinstance(room, dict) and room["class_id"] == source)
    rooms.append(
        {
            "class_id": destination,
            "exit_to": source,
            "exit_position": list(guide.position),
            "spawn": list(arrival),
            "ground_poles": source_room["ground_poles"],
            "require_ground_contact": True,
            "move_speed": scene.move_speed,
            "arrival_only": True,
        }
    )
    append_scene_actors(world, {source: actors})
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"].append(
        {
            "scene_class": source,
            "server_id": opponent.server_id,
            "hp": monster["hp"],
            "requires_mission": policy["challenge"]["mission_id"],
        }
    )
    with staged_toml(owner, world) as temporary_map:
        created = False
        try:
            with combat_output.open("xb") as stream:
                created = True
                stream.write(tomlkit.dumps(combat).encode("utf-8"))
            mapped = {owner: temporary_map, combat_owner: combat_output}
            edited = [mapped.get(path, path) for path in config]

            def build(staged_scenes, previous):
                """Validate arrival, return and combat rules against the staged world."""
                if previous != existing:
                    raise ValueError("The prepared map changed an existing mission")
                new = {row["mission_id"]: parse_mission(row, None) for row in rows}
                validate_arrival_scene(new[rows[0]["mission_id"]], staged_scenes)
                parse_combat(combat_profile.unwrap(), staged_scenes, previous | new)
                return rows

            return attach_quests(
                edited, output, build, "Includes the authored private choice episode.", with_previous=True
            )
        except BaseException:
            if created:
                combat_output.unlink(missing_ok=True)
            raise


def main():
    """Compile the author pack beside the supplied map and combat owners."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    for name in ("pack", "output", "combat-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    with cache_catalog_reads():
        result = attach_private_choice(
            [path.resolve() for path in args.config], policy, args.output.resolve(), args.combat_output.resolve()
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
