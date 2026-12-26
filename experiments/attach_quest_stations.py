"""Attach authored timers, silver payments and inspections at existing contacts."""

import argparse
import json
import tomllib
from graphlib import TopologicalSorter
from math import dist
from pathlib import Path

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import attach_quests, contact_point
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import predecessor_links, read_mission_links
from pwm.config.scenario import resolve_scenario
from pwm.game.global_missions import MissionArea


def reading_quest(reading, scene_class, parent_id):
    """Build the native explicit confirmation for a delivered note."""
    action = {"read_message": True}
    if "recover_reading_after_turn_in" in reading:
        action["recover_reading_after_turn_in"] = reading["recover_reading_after_turn_in"]
    return {
        "mission_id": reading["mission_id"],
        "scene_class": scene_class,
        "npc": None,
        "prerequisite_id": parent_id,
        "can_abandon": False,
        "action": action,
        "experience": reading["experience"],
        "silver": reading["silver"],
    }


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
        rows.append(reading_quest(reading, parent["scene_class"], parent["mission_id"]))
    if len(rows) != policy["mission_count"]:
        raise ValueError("Station pack does not match the declared scope")
    return rows


def attach_reading_followups(config, output, readings):
    """Attach ordered note confirmations to explicitly named public reports.

    Args:
        config: Existing launch documents in order.
        output: New launch document beside the quest owner.
        readings: Author-selected note confirmations with source reports and payouts.

    Returns:
        Compiled mission counts.

    Raises:
        ValueError: The source report or its walking approach is unavailable.
    """
    links = {reading["prerequisite_id"]: reading["mission_id"] for reading in readings}
    if len(links) != len(readings):
        raise ValueError("An installed report can open only one reading")

    def build(scenes, previous):
        """Validate the parent report against its declared public scene."""
        rows = []
        with cache_route_searches():
            for reading in readings:
                parent_id = reading["prerequisite_id"]
                parent = previous.get(parent_id)
                scene = scenes[reading["scene_class"]]
                report = parent.turn_in_npc if parent is not None else None
                if (
                    not scene.supports_public_return
                    or not scene.require_ground_contact
                    or report is None
                    or report.scene_class != scene.class_id
                    or report.area is None
                ):
                    raise ValueError(f"Reading {reading['mission_id']} requires a mounted public report")
                route_to(scene, scene.spawn, report.area, dry_only=True)
                rows.append(reading_quest(reading, scene.class_id, parent_id))
        return rows

    return attach_quests(
        config,
        output,
        build,
        "Includes the authored confirmations of delivered notes.",
        with_previous=True,
        reading_links=links,
    )


def calendar_steps(policy, catalog):
    """Resolve daily reports joined exclusively by client-side story steps.

    Args:
        policy: Initial receipt, ordered reports, branch count and local payout.
        catalog: Mounted mission links including client flags and goal types.

    Returns:
        Sequential manual reports with a separate world reset after each acceptance.

    Raises:
        ValueError: A route is missing, cyclic or requires another server receipt.
    """
    incoming = predecessor_links(catalog, catalog)
    previous = policy["prerequisite_id"]
    steps = []
    for key in policy["reports"]:
        if key not in catalog or catalog[key][0] or catalog[key][2][1] != 19 or key == previous:
            raise ValueError(f"Expected a server calendar objective at {key}")
        pending, routes = [key], {}
        while pending:
            current = pending.pop()
            if current in routes:
                continue
            parents = incoming[current]
            if not parents:
                raise ValueError(f"Calendar route to {key} has no previous report")
            routes[current] = tuple(parents)
            for parent in parents:
                if catalog[parent][0]:
                    pending.append(parent)
                elif parent != previous:
                    raise ValueError(f"Calendar route to {key} needs a different report: {parent}")
        TopologicalSorter(routes).prepare()
        branches = max(len(parents) for parents in routes.values())
        expected = policy.get("profession_paths", 1) if key == policy["reports"][-1] else 1
        if branches != expected:
            raise ValueError(f"Expected {expected} converging paths before report {key}")
        steps.append(
            {"mission_id": key, "experience": 0, "silver": policy["silver"], "action": {"next_world_reset": True}}
        )
        previous = key
    return steps


def main():
    """Compile an authored station pack in the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.pack.open("rb") as stream:
        policy = tomllib.load(stream)
    config, output = [path.resolve() for path in args.config], args.output.resolve()
    if "calendar" in policy:
        source = resolve_scenario(ConfigFiles.load(config))
        catalog = read_mission_links(Path(source["game_profession_cdn_root"]))
        chain = policy.pop("calendar")
        chain["steps"] = calendar_steps(chain, catalog)
        policy["chains"] = [chain]
    if "reading_followups" in policy:
        report = attach_reading_followups(config, output, policy["reading_followups"])
    else:
        report = attach_quests(
            config,
            output,
            lambda scenes: build_station_quests(policy, scenes),
            "Includes the authored timer, payment, and inspection chains.",
        )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
