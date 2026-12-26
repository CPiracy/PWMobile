"""Attach grounded public captures whose contacts are bound to the mounted catalog."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from math import dist
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import add_scene_profiles
from attach_quest_defeats import CONTACT_RADIUS, append_scene_actors, staged_toml
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from attach_quest_progression_levels import grounded_position
from compile_quest_balance import BalancePlan
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_links
from pwm.config.profile_fields import Distance, Id, Point
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions, validate_pickup_scene
from quest_campaign import Step, ordered_steps


class Actor(Model):
    """Override a local placement when the source refers to an unavailable room."""

    server_id: Id
    model: Id | None = None
    position: Point | None = None


class CaptureStep(Step):
    """Describe one report with a minimum number of distinct targets."""

    city: Id
    contact: Id | None = None
    count: Id = 1
    actors: list[Actor]


class CapturePack(Model):
    """Collect capture assignments with a shared radius and hold time."""

    mission_count: Id
    radius: Distance
    seconds: Id
    assignments: list[CaptureStep]


def bind_targets(step, graph, facts):
    """Resolve unambiguous target slots without reusing coordinates from another map.

    Args:
        step: Authored mission and placements.
        graph: Mounted transition catalog.
        facts: Matching dictionary row agreed by all localizations.

    Returns:
        Server IDs, model IDs and candidate placement coordinates.

    Raises:
        ValueError: A type, identity or source map is inconsistent.
    """
    if graph[step.id][2][1] != 7 or len(step.after) != 1 or len(step.actors) < step.count:
        raise ValueError(f"Expected a single-parent room objective for {step.id}")
    result = []
    for actor in step.actors:
        data_id = actor.model or int(facts["TarNpcDataID0"])
        if data_id <= 0:
            raise ValueError(f"Missing target model for {step.id}")
        point = actor.position
        if point is None:
            if int(facts["TarNpcSceneID0"]) != step.city:
                raise ValueError(f"{step.id} requires a local placement on {step.city}")
            point = [float(facts[f"TarPos{axis}0"]) for axis in "XYZ"]
        result.append((actor.server_id, data_id, point))
    return result


def build_captures(pack, graph, catalog, levels, plan, scenes, previous):
    """Check all admission paths, actor identities, surfaces and journeys.

    Args:
        pack: Reviewed public capture assignments.
        graph: Mounted client and server mission links.
        catalog: Numeric target and source slots.
        levels: NPC model levels from the mounted catalog.
        plan: Local reward and objective policy.
        scenes: Mounted map profiles.
        previous: Installed mission objects.

    Returns:
        New quest rows and additional stationary actors by public scene.

    Raises:
        ValueError: A target, route, price or prerequisite does not match.
    """
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    occupied = {npc.server_id for scene in scenes.values() for npc in scene.npcs}
    rows, additions = [], defaultdict(list)
    for step in ordered_steps(pack, graph, previous):
        facts, scene = catalog[step.id], scenes[step.city]
        goal = goals[step.id]
        if goal.kind != "capture":
            raise ValueError(f"Unexpected objective kind for {step.id}")
        pending = additions[step.city]

        def place(server_id, model, hint):
            """Add one stationary, non-combat actor without hiding an existing contact."""
            point = grounded_position(scene, hint)
            if server_id in occupied or any(
                dist(npc.position, point) <= pack.radius for npc in (*scene.npcs, *pending)
            ):
                raise ValueError(f"Occupied actor placement for {server_id} in scene {step.city}")
            actor = SceneNpc(server_id, model, point, int(levels[model]["Level"]), 0)
            pending.append(actor)
            occupied.add(server_id)
            return actor

        if step.contact is None:
            hint = tuple(float(facts[f"AceptPos{axis}"]) for axis in "XYZ")
            contacts = [
                npc
                for npc in scene.npcs
                if int(facts["AceptNpcSceneID"]) == step.city
                and int(facts["AceptNpcDataID"]) == npc.data_id
                and dist(npc.position, hint) <= CONTACT_RADIUS
            ]
        else:
            contacts = [npc for npc in scene.npcs if npc.server_id == step.contact]
        if len(contacts) != 1:
            raise ValueError(f"Expected a single report contact for {step.id}")
        giver = contacts[0]
        point = contact_point(scene, giver.position, giver, CONTACT_RADIUS)
        actors = []
        for binding in bind_targets(step, graph, facts):
            actor = place(*binding)
            area = MissionArea(actor.position, pack.radius)
            point = route_to(scene, point, area, require_step=True, dry_only=True, pickup=True)[-1]
            actors.append({"server_id": actor.server_id, "data_id": actor.data_id, "position": list(actor.position)})
        contact_point(scene, point, giver, CONTACT_RADIUS)
        capture = {"count": step.count, "radius": pack.radius, "seconds": pack.seconds, "actors": actors}
        row = {
            "mission_id": step.id,
            "prerequisite_id": step.after[0],
            "scene_class": step.city,
            "npc": {"data_id": giver.data_id, "position": list(giver.position), "radius": CONTACT_RADIUS},
            "action": {"capture": capture},
            **plan.payouts[goal.pay].model_dump(exclude_none=True),
        }
        if step.min_level > 1:
            row["access"] = {"min_level": step.min_level}
        updated = replace(scene, npcs=scene.npcs + tuple(pending))
        validate_pickup_scene(parse_mission(row, None), {step.city: updated})
        rows.append(row)
    return rows, additions


@cache_catalog_reads()
def attach(configs, policy, output):
    """Compile the selected routes and atomically verify a fresh world profile.

    Args:
        configs: Existing launch layers, with the world first.
        policy: Capture policy beside the balance plan.
        output: New sibling of the input world.

    Returns:
        Counts checked by the ordinary profile loader.
    """
    pack = CapturePack.model_validate(read_profile_document(policy))
    plan = BalancePlan.model_validate(read_profile_document(policy.with_name("quest-balance.toml")))
    settings, primary, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    graph = read_mission_links(root)
    fields = ("TarNpcDataID0", "TarNpcSceneID0", "AceptNpcDataID", "AceptNpcSceneID")
    locations = tuple(f"TarPos{axis}0" for axis in "XYZ") + tuple(f"AceptPos{axis}" for axis in "XYZ")
    catalog = localized_rows(root, "MisDictionary", {step.id for step in pack.assignments}, fields + locations)
    models = {model for step in pack.assignments for _, model, _ in bind_targets(step, graph, catalog[step.id])}
    levels = localized_rows(root, "NpcAttr", models, ("Level",), integers=True)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    with cache_route_searches():
        rows, actors = build_captures(pack, graph, catalog, levels, plan, scenes, parse_missions(options["quest"]))
    world = tomlkit.parse(configs[0].read_text(encoding="utf-8-sig"))
    add_scene_profiles(world["scenario"]["profiles"], scenes, root, {key: () for key in actors})
    append_scene_actors(world, actors)
    with staged_toml(configs[0], world) as path:
        return attach_quests(
            [path, *configs[1:]], output, lambda _: rows, "Includes the local public capture assignments."
        )


def main():
    """Compile contacts on the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(attach([path.resolve() for path in args.config], args.pack, args.output.resolve())))


if __name__ == "__main__":
    main()
