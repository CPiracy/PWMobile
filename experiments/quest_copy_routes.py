"""Check hypothetical walking routes for shared quest encounters on mounted copy terrain."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from acceptance_navigation import route_to
from audit_mission_targets import audit, current_fields
from quest_source_spawns import compact_route

from pwm.config.mission_destinations import mounted_ground
from pwm.config.starter_missions import grounded_objective
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionArea


def checked_trip(key, scene_id, entry, target, ground, *, planner=route_to):
    """Check both legs using the same projected copy entrance and the actual last step.

    Args:
        key: Objective ID for the terrain checks.
        scene_id: Destination scene class.
        entry: Candidate entry from a matching source scene.
        target: Mounted dictionary contact, never used to place an actor.
        ground: Destination POLE grid.
        planner: Bounded candidate path generator.

    Returns:
        Terrain corrections and checked step counts or the first rejected leg.
    """
    try:
        start = tuple(grounded_objective(key, scene_id, entry, ground))
        end = tuple(grounded_objective(key, scene_id, target, ground))
        scene = Scene(scene_id, start, ground=ground, require_ground_contact=True)
    except ValueError:
        return {"status": "ground_unavailable"}
    result = {"entry_adjusted": start[1] != entry[1], "target_adjusted": end[1] != target[1]}
    position = start
    for leg, destination in (("outward", end), ("return", start)):
        area = MissionArea(destination, 0.5)
        try:
            path = planner(scene, position, area)
            compact_route(scene, position, path)
        except (ValueError, AssertionError):
            return result | {"status": leg + "_unverified"}
        position = tuple(path[-1]) if path else position
        if not scene.reaches_objective(position, area):
            return result | {"status": leg + "_unverified"}
        result[leg + "_steps"] = len(path)
    return result | {"status": "round_trip"}


def project_routes(root, evidence):
    """Project a verified source entrance into its matching private scene.

    Args:
        root: Mounted resources used for the fresh encounter audit.
        evidence: Numeric target audit including shared server and client copies.

    Returns:
        Per-slot route results. These omit combat, NPC movement, callback timing
        and actual choice of spawn. No result authorizes a mission or payout.
    """
    groups = evidence["shared_copy_targets"]
    scenes = {m["scene_id"] for group in groups for m in group["members"]}
    poles, _ = current_fields(root, "SceneClass", scenes, ("ScenePolesInfo",))
    records = evidence["missions"] | evidence["client_copies"]
    results = []
    for group in groups:
        for member in group["members"]:
            key, city = member["step_id"], member["scene_id"]
            slot = next(s for s in records[key]["slots"] if s["index"] == member["slot"])
            entry, target = slot["entry"], slot["mounted_target"]
            scene = evidence["scenes"][city]
            row = member | {"actor_id": group["actor_id"], "copy_script_id": group["copy_script_id"]}
            results.append(row)
            if (
                scene["kind"] != "private"
                or slot["entry_scene_comparison"] != "exact"
                or entry["scene_id"] != scene["attributes"].get("SourceSceneClass")
                or not entry["position"]
                or not target["position"]
                or entry["flight"] != 0
                or target["flight"] != 0
            ):
                row["status"] = "unverified_projection"
                continue
            if city not in poles:
                row["status"] = "terrain_unavailable"
                continue
            try:
                _, ground = mounted_ground(root, poles[city], city)
            except (OSError, ValueError):
                row["status"] = "terrain_unavailable"
                continue
            row.update(checked_trip(key, city, entry["position"], target["position"], ground))
    return dict(
        scope="projected_copy_geometry_only",
        radius=0.5,
        groups=len(groups),
        summary=Counter(row["status"] for row in results),
        routes=results,
    )


def main():
    """Verify common encounter terrain from fresh local evidence without starting the game."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Local numerical reference for missing tables")
    parser.add_argument("--schema", type=Path, required=True, help="Matching field declarations or - for stdin")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted resource directory")
    parser.add_argument("--baseline", type=Path, required=True, help="Initial mission inventory")
    parser.add_argument("--package", type=Path, required=True, help="Audited batch directory")
    args = parser.parse_args()
    try:
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        evidence = audit(args.apk, schema, args.catalog_root, args.baseline, args.package)
        result = project_routes(args.catalog_root, evidence)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
