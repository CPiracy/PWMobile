"""Compile independently authored follow-ups on mounted public maps."""

import argparse
import json
import tomllib
from collections import defaultdict
from graphlib import TopologicalSorter
from math import dist
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import contact_point
from attach_quest_item_operations import attach_item_profile
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.navigation import wire_height


def parents(rule):
    """Return all authored predecessor alternatives in declaration order."""
    if "prerequisite_id" in rule and "prerequisite_any_of" in rule:
        raise ValueError(f"Mission {rule['id']} supplies both prerequisite forms")
    if "prerequisite_any_of" in rule:
        return tuple(rule["prerequisite_any_of"])
    return (rule["prerequisite_id"],) if rule.get("prerequisite_id") is not None else ()


def local_contact(scene, server_id, radius, origin):
    """Resolve a peaceful public contact and verify the approach by foot."""
    npc = next((actor for actor in scene.npcs if actor.server_id == server_id and actor.force == 1), None)
    if npc is None:
        raise ValueError(f"Scene {scene.class_id} lacks peaceful contact {server_id}")
    point = contact_point(scene, origin, npc, radius)
    return npc, point, {"data_id": npc.data_id, "position": list(npc.position), "radius": radius}


def verify_walk(scene, start, area, npc, contact_radius):
    """Verify a dry outward route and a return to the reporting contact."""
    path = route_to(scene, start, area, require_step=True, dry_only=True)
    contact_point(scene, path[-1], npc, contact_radius)


def build_followups(policy, scenes, prior_scenes, craft=None, *, earlier_pickups=()):
    """Resolve author rules into checked native quests, actors and drop owners.

    Args:
        policy: Explicit objective, contact, reward and encounter settings.
        scenes: Mounted scenes by class.
        prior_scenes: Earlier mission IDs and their completion scenes.
        craft: The existing craft profile, when gathering is authored.
        earlier_pickups: Scene, creature and item combinations used by earlier quests.

    Returns:
        Ordered quest rows, new scene actors and combat rules.

    Raises:
        ValueError: A contact, dependency, pickup source or objective is unavailable.
    """
    entries = policy["quests"]
    rules = {rule["id"]: rule for rule in entries}
    if len(rules) != len(entries) or len(rules) != policy["mission_count"] or rules.keys() & prior_scenes.keys():
        raise ValueError("The authored follow-up IDs must be unique and match the declared scope")
    completion = prior_scenes | {mid: rule["scene_class"] for mid, rule in rules.items()}
    graph = {}
    for mid, rule in sorted(rules.items()):
        dependencies = parents(rule)
        access = rule.get("access", {})
        if any(key not in completion for key in dependencies) or (
            dependencies and not any(completion[key] == rule["scene_class"] for key in dependencies)
        ):
            raise ValueError(f"Mission {mid} has no reachable prerequisite on scene {rule['scene_class']}")
        ordered = (*dependencies, *access.get("all_of", ()), *access.get("any_of", ()))
        graph[mid] = tuple(key for key in ordered if key in rules)

    radius = policy["contact_radius"]
    objective_radius = policy["objective_radius"]
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    positions = {key: {actor.position for actor in scene.npcs} for key, scene in scenes.items()}
    drops = set(earlier_pickups)
    source = craft["source"] if craft else None
    actors = defaultdict(list)
    rows, targets = [], []
    with cache_route_searches():
        for mid in TopologicalSorter(graph).static_order():
            spec = rules[mid]
            scene = scenes[spec["scene_class"]]
            if not scene.supports_public_return or not scene.require_ground_contact or not scene.start_professions:
                raise ValueError(f"Mission {mid} needs a permanent map reachable from a normal start")
            giver, start, contact = local_contact(scene, spec["giver"], radius, scene.spawn)
            kind = spec["kind"]
            recipient = contact
            if kind == "inspect":
                point = tuple(map(wire_height, scene.ground.resolve_entry(spec["position"], recovery=True)))
                if dist(point, giver.position) <= radius + objective_radius:
                    raise ValueError(f"Mission {mid} inspection overlaps the reporting contact")
                verify_walk(scene, start, MissionArea(point, objective_radius), giver, radius)
                action = {"position": list(point), "radius": objective_radius, "requires_interaction": True}
            else:
                operation = {
                    "kind": kind,
                    "item_id": spec["item_id"],
                    "count": spec["count"],
                    "scene_class": scene.class_id,
                }
                if kind == "deliver":
                    receiver, _, recipient = local_contact(scene, spec["recipient"], radius, start)
                    if receiver.data_id == giver.data_id or dist(receiver.position, giver.position) <= 2 * radius:
                        raise ValueError(f"Mission {mid} requires a distinct physical recipient")
                    operation.update(source_id=receiver.data_id, issue_at_accept=True)
                elif kind == "gather":
                    if source is None or any(
                        source[key] != value
                        for key, value in (
                            ("scene_class", scene.class_id),
                            ("pos_id", spec["source_id"]),
                            ("item_id", spec["item_id"]),
                        )
                    ):
                        raise ValueError(f"Mission {mid} lacks the selected gathering node")
                    area = MissionArea(tuple(source["position"]), source["radius"])
                    verify_walk(scene, start, area, giver, radius)
                    operation.update(source_id=spec["source_id"], count_by=spec.get("count_by", "operations"))
                elif kind == "pickup":
                    creature, item = spec["creature"], spec["item_id"]
                    server_id = policy["actor_base"] + mid
                    point = tuple(map(wire_height, scene.ground.resolve_entry(spec["ground_hint"], recovery=True)))
                    identity = (scene.class_id, creature, item)
                    if (
                        server_id in occupied
                        or point in positions[scene.class_id]
                        or identity in drops
                        or (None, creature, item) in drops
                        or not scene.accepts_saved_position(point, scene.ground_profile)
                    ):
                        raise ValueError(f"Mission {mid} has a conflicting or unavailable ground drop")
                    verify_walk(scene, start, MissionArea(point, objective_radius), giver, radius)
                    drops.add(identity)
                    positions[scene.class_id].add(point)
                    actors[scene.class_id].append(SceneNpc(server_id, creature, point, 1, 2))
                    targets.append(
                        {
                            "scene_class": scene.class_id,
                            "server_id": server_id,
                            "hp": policy["opponent_hp"],
                            "shared_respawn_ms": policy["respawn_ms"],
                            "victory_drop": {"item_id": item, "quantity": 1},
                        }
                    )
                    operation["source_id"] = creature
                else:
                    raise ValueError(f"Unsupported follow-up kind {kind!r}")
                action = {"item_operation": operation}
            prerequisite = (
                {"prerequisite_any_of": spec["prerequisite_any_of"]}
                if "prerequisite_any_of" in spec
                else {"prerequisite_id": spec.get("prerequisite_id")}
            )
            rows.append(
                {
                    "mission_id": mid,
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": recipient,
                    "action": action,
                    "experience": spec["experience"],
                    "silver": spec["silver"],
                    **prerequisite,
                    **({"access": spec["access"]} if spec.get("access") else {}),
                }
            )
    return rows, actors, targets


def verify_gather_budget(craft, operations):
    """Require enough starting vigor to complete all authored gathering objectives."""
    if craft is None:
        return
    source = craft["source"]
    attempts = sum(
        rule.count if rule.count_by == "operations" else (rule.count + source["quantity"] - 1) // source["quantity"]
        for rule in operations
        if rule.kind == "gather"
    )
    limit = craft.get("gather_limit")
    if attempts * source["vigor"] > craft["starting_vigor"] or (limit is not None and attempts > limit):
        raise ValueError("The authored gathering objectives exceed the starting gathering budget")


def verify_followup_routes(scenes, quests, ids):
    """Verify a walk between each locally linked report and the next giver."""
    with cache_route_searches():
        for mid in ids:
            quest = quests[mid]
            scene = scenes[quest.scene_class]
            for parent_id in quest.prerequisites:
                report = quests[parent_id].turn_in_npc
                if report is None or report.scene_class != scene.class_id:
                    continue
                approach = route_to(scene, scene.spawn, report.area, dry_only=True)
                route_to(scene, approach[-1] if approach else scene.spawn, quest.npc.area, dry_only=True)


def attach_followups(config, policy, output, combat_output):
    """Compile the author pack while preserving all already loaded quest rules."""

    def build(scenes, options):
        """Check dependencies against the effective profile before writing the new world."""
        before = parse_missions(options["quest"])
        completion = {
            mid: quest.turn_in_npc.scene_class if quest.turn_in_npc else quest.scene_class
            for mid, quest in before.items()
        }
        earlier_pickups = {
            (action.scene_class, action.source_id, action.item_id)
            for quest in before.values()
            if (action := quest.item_operation) is not None and action.kind == "pickup"
        }
        craft = options.get("craft")
        rows, actors, targets = build_followups(policy, scenes, completion, craft, earlier_pickups=earlier_pickups)
        combined = parse_missions([*options["quest"], *rows])
        verify_followup_routes(scenes, combined, (row["mission_id"] for row in rows))
        verify_gather_budget(craft, (quest.item_operation for quest in combined.values() if quest.item_operation))
        return rows, actors, targets

    pickup_items = {rule["item_id"] for rule in policy["quests"] if rule["kind"] == "pickup"}
    parcels = {rule["item_id"] for rule in policy["quests"] if rule["kind"] == "deliver"}
    return attach_item_profile(
        config,
        output,
        combat_output,
        build,
        discardable_items=pickup_items - parcels,
        ground_seconds=policy["ground_seconds"] if pickup_items else None,
    )


def main():
    """Build the authored follow-up profile from the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_followups(
        [path.resolve() for path in args.config], policy, args.output.resolve(), args.combat_output.resolve()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
