"""Attach authored ordered observation stations to a mounted world profile."""

import argparse
import json
import tomllib
from math import dist
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import attach_quests, contact_point
from pwm.game.global_missions import MissionArea


def build_observations(policy, scenes, previous):
    """Resolve public contacts and verify each walking leg of the new observations.

    Args:
        policy: Ordered observation stations with actual mounted actor IDs and payouts.
        scenes: Mounted scenes by class.
        previous: Existing mission rules that authorize visits.

    Returns:
        Native mission rows for the approved observation sequences.

    Raises:
        ValueError: A predecessor, stage witness, or required contact is unsuitable.
    """
    radius = policy["contact_radius"]
    rows = []
    with cache_route_searches():
        for rule in policy["observations"]:
            mid, scene_id, parent_id = (rule[key] for key in ("mission_id", "scene_class", "prerequisite_id"))
            scene = scenes[scene_id]
            prior = previous.get(parent_id)
            report = prior.turn_in_npc if prior is not None else None
            if (
                not scene.supports_public_return
                or not scene.require_ground_contact
                or scene.move_speed is None
                or report is None
                or report.scene_class != scene_id
                or report.area is None
            ):
                raise ValueError(f"Observation {mid} requires a mounted public report")
            actors = {npc.server_id: npc for npc in scene.npcs if npc.force == 1}
            contact = actors.get(rule["contact"])
            if contact is None:
                raise ValueError(f"Observation {mid} requires a mounted peaceful contact")
            start = contact_point(scene, scene.spawn, contact, radius)
            path = route_to(scene, scene.spawn, report.area, dry_only=True)
            contact_point(scene, path[-1] if path else scene.spawn, contact, radius)
            position = start
            stages = []
            for stop in rule["stops"]:
                witness = actors.get(stop["witness"])
                area = MissionArea(tuple(stop["position"]), stop["radius"])
                if (
                    witness is None
                    or dist(witness.position, area.position) > 5
                    or dist(contact.position, area.position) <= radius + area.radius
                    or not scene.accepts_entry_position(area.position, scene.ground_profile)
                ):
                    raise ValueError(f"Observation {mid} needs a grounded stage near a mounted witness")
                path = route_to(scene, position, area, require_step=True, dry_only=True)
                position = path[-1]
                stages.append({"position": list(area.position), "radius": area.radius, "seconds": stop["seconds"]})
            contact_point(scene, position, contact, radius)
            rows.append(
                {
                    "mission_id": mid,
                    "scene_class": scene_id,
                    "npc": {"data_id": contact.data_id, "position": list(contact.position), "radius": radius},
                    "prerequisite_id": parent_id,
                    "action": {"observe_sequence": stages},
                    "experience": rule["experience"],
                    "silver": rule["silver"],
                }
            )
    return rows


def main():
    """Validate and write a separate launch profile containing the observation pack."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)

    def build(scenes, previous):
        """Compile the author policy against the unmodified base profile."""
        return build_observations(policy, scenes, previous)

    result = attach_quests(
        [path.resolve() for path in args.config],
        args.output.resolve(),
        build,
        "Includes the authored ordered public observations.",
        with_previous=True,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
