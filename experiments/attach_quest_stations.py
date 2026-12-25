"""Attach authored timers, silver payments and inspections at existing contacts."""

import argparse
import json
import tomllib
from math import dist
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import attach_quests, contact_point

from pwm.game.global_missions import MissionArea


def build_station_quests(policy, scenes):
    """Resolve existing contacts and build native manual quest chains.

    Args:
        policy: Ordered station chains using native wait, payment, or inspection actions.
        scenes: Mounted scene profiles keyed by scene class.

    Returns:
        Quest rows with explicit prerequisites and native contact bindings.

    Raises:
        ValueError: A contact, action, point, or mission count disagrees with the policy.
    """
    rows = []
    with cache_route_searches():
        for chain in policy["chains"]:
            scene = scenes[chain["scene_class"]]
            if not scene.require_ground_contact or scene.arrival_only:
                raise ValueError(f"Station requires checked ground in scene {scene.class_id}")
            npc = next((npc for npc in scene.npcs if npc.server_id == chain["contact"]), None)
            if npc is None:
                raise ValueError(f"Station contact {chain['contact']} is absent from scene {scene.class_id}")
            radius = chain["contact_radius"]
            start = contact_point(scene, scene.spawn, npc, radius)
            contact = {"data_id": npc.data_id, "position": list(npc.position), "radius": radius}
            prerequisites = {key: chain[key] for key in ("prerequisite_id", "prerequisite_any_of") if key in chain}
            if not prerequisites:
                prerequisites = {"prerequisite_id": None}
            for step in chain["steps"]:
                action = step["action"]
                fields = set(action)
                if fields == {"position", "radius", "requires_interaction"} and action["requires_interaction"] is True:
                    goal = MissionArea(tuple(action["position"]), action["radius"])
                    if dist(goal.position, npc.position) <= goal.radius + radius:
                        raise ValueError(f"Inspection point overlaps the report contact for {step['mission_id']}")
                    path = route_to(scene, start, goal, require_step=True, dry_only=True)
                    contact_point(scene, path[-1], npc, radius)
                elif fields not in ({"countdown_seconds"}, {"next_world_reset"}) and (
                    fields != {"pay_silver"} or step["silver"] != 0
                ):
                    raise ValueError(f"Unsupported station action for mission {step['mission_id']}")
                row = {
                    "mission_id": step["mission_id"],
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": contact,
                    "action": action,
                    "experience": step["experience"],
                    "silver": step["silver"],
                    **prerequisites,
                }
                if "access" in step:
                    row["access"] = step["access"]
                rows.append(row)
                prerequisites = {"prerequisite_id": step["mission_id"]}
    stations = {row["mission_id"]: row for row in rows}
    for reading in policy.get("readings", []):
        mid = reading["mission_id"]
        parent = stations.get(reading["station_id"])
        if parent is None or not parent["action"].get("requires_interaction") or "auto_accept_next" in parent:
            raise ValueError(f"Reading {mid} requires a new inspection with an available follow-up")
        parent["auto_accept_next"] = mid
        rows.append(
            {
                "mission_id": mid,
                "scene_class": parent["scene_class"],
                "npc": None,
                "prerequisite_id": parent["mission_id"],
                "can_abandon": False,
                "action": {"read_message": True},
                "experience": reading["experience"],
                "silver": reading["silver"],
            }
        )
    if len(rows) != policy["mission_count"]:
        raise ValueError("Station pack does not match the declared scope")
    return rows


def main():
    """Compile an authored station pack in the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    report = attach_quests(
        [path.resolve() for path in args.config],
        args.output.resolve(),
        lambda scenes: build_station_quests(policy, scenes),
        "Includes the authored timer, payment, and inspection chains.",
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
