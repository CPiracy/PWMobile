"""Attach independently authored walking objectives to a world launch profile."""

import argparse
import json
import tomllib
from math import dist
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import attach_quests, contact_point
from pwm.game.global_missions import MissionArea


def build_reaches(policy, scenes):
    """Compile manually accepted reaches after validating every approach and return.

    Args:
        policy: Authored contacts, waypoints, dependencies, and rewards.
        scenes: Mounted scene profiles keyed by class ID.

    Returns:
        Native quest rows and the protocol test bindings for each row.

    Raises:
        AssertionError: A contact or waypoint cannot be reached on foot.
        ValueError: A route, contact, or mission count disagrees with the policy.
    """
    radius = policy["goal_radius"]
    contact_radius = policy["contact_radius"]
    size = policy["maximum_route_length"]
    if type(size) is not int or size < 1:
        raise ValueError("maximum_route_length must be a positive integer")
    rows, bindings = [], []
    with cache_route_searches():
        for route in policy["routes"]:
            scene = scenes[route["scene_class"]]
            if not scene.require_ground_contact or scene.arrival_only or scene.party_instance_size is not None:
                raise ValueError(f"Scene {scene.class_id} is not a permanent reach map with terrain checks")
            npc = next((npc for npc in scene.npcs if npc.server_id == route["contact"]), None)
            if npc is None:
                raise ValueError(f"Contact {route['contact']} is not loaded in scene {scene.class_id}")
            contact = {"data_id": npc.data_id, "position": list(npc.position), "radius": contact_radius}
            goal = MissionArea(tuple(route["waypoint"]), radius)
            if dist(npc.position, goal.position) <= radius + contact_radius:
                raise ValueError(f"Goal overlaps contact {npc.server_id} in scene {scene.class_id}")
            source = contact_point(scene, scene.spawn, npc, contact_radius)
            path = route_to(scene, source, goal, require_step=True, dry_only=True)
            contact_point(scene, path[-1], npc, contact_radius)
            prerequisites = route.get("prerequisites", {})
            route_ids = {str(mission_id) for ids in route["missions"].values() for mission_id in ids}
            if not isinstance(prerequisites, dict) or not prerequisites.keys() <= route_ids:
                raise ValueError(f"Reach prerequisites must refer to missions assigned at contact {npc.server_id}")
            for tier, ids in route["missions"].items():
                payout = policy["payouts"][tier]
                if payout.keys() != {"experience", "silver"}:
                    raise ValueError(f"Walking payout {tier!r} must define experience and silver")
                for index, mission_id in enumerate(ids):
                    previous = prerequisites.get(str(mission_id), ids[index - 1] if index % size else None)
                    rows.append(
                        {
                            "mission_id": mission_id,
                            "scene_class": scene.class_id,
                            "npc": contact,
                            "turn_in_npc": contact,
                            "action": {"position": list(goal.position), "radius": radius},
                            "prerequisite_id": previous,
                            "experience": payout["experience"],
                            "silver": payout["silver"],
                        }
                    )
                    bindings.append(
                        {
                            "mission_id": mission_id,
                            "scene_class": scene.class_id,
                            "giver_server_id": npc.server_id,
                            "recipient_server_id": npc.server_id,
                            "prerequisite_id": previous,
                            "intent": route["intent"],
                        }
                    )
    if len(rows) != policy["mission_count"]:
        raise ValueError("Reach pack does not match the declared scope")
    return rows, bindings


def main():
    """Compile a checked walking pack in the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bindings", type=Path)
    args = parser.parse_args()
    config = [path.resolve() for path in args.config]
    output = args.output.resolve()
    bindings_path = args.bindings.resolve() if args.bindings is not None else None
    if bindings_path is not None:
        if bindings_path in {*config, args.pack.resolve(), output} or bindings_path.exists():
            parser.error("--bindings must be a new file distinct from the launch profiles and pack")
        if not bindings_path.parent.is_dir():
            parser.error("--bindings requires an existing parent directory")
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    bindings = []

    def build(scenes):
        """Record native IDs for verifying the generated routes by protocol."""
        rows, entries = build_reaches(policy, scenes)
        bindings.extend(entries)
        return rows

    report = attach_quests(
        config,
        output,
        build,
        "Includes the authored walking pack. Rewards are test values.",
    )
    if bindings_path is not None:
        with bindings_path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(bindings, indent=2) + "\n")
    print(json.dumps(report | {"scenes": sorted({row["scene_class"] for row in bindings})}))


if __name__ == "__main__":
    main()
