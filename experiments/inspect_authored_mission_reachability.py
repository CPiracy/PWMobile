"""Inspect whether a bounded route reaches one positional objective in an authored scenario."""

import argparse
import json
from itertools import pairwise
from math import dist
from pathlib import Path

from acceptance_navigation import MAX_SEARCH_POSITIONS, route_to

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import read_quest_profile, scenario_scene
from pwm.game.global_game import valid_position
from pwm.game.global_missions import parse_missions


def inspect_reachability(source, mission_id, start):
    """Search for a checked objective contact from an explicitly specified position.

    Args:
        source: Authored scenario TOML path or ordered list of paths.
        mission_id: Mission with a positional objective in that scenario.
        start: Explicit initial position in the objective scene.

    Returns:
        Bounded geometric route evidence and unverified objective admission.

    Raises:
        ValueError: A position, authored mission or scene is invalid.
        OSError: An existing scenario or terrain input could not be read.
    """
    if type(mission_id) is not int or mission_id <= 0:
        raise ValueError("Mission ID must be positive")
    if not valid_position(start):
        raise ValueError("Invalid start position")
    files = ConfigFiles.load([source] if isinstance(source, Path) else source)
    options = resolve_scenario(files)
    mission = parse_missions(read_quest_profile(options.get("game_quest"))).get(mission_id)
    if mission is None or mission.action is None:
        raise ValueError("The authored mission requires a positional objective")
    sources = (options.get("game_scene"), *options.get("game_extra_scene", []))
    for profile in sources:
        if profile is not None:
            scene = scenario_scene(profile)
            if scene.class_id == mission.scene_class:
                break
    else:
        raise ValueError("The objective scene is missing from the authored scenario")
    result = {
        "mission_id": mission_id,
        "scene_class": mission.scene_class,
        "start": list(start),
        "target": list(mission.action.position),
        "radius": mission.action.radius,
        "search_limit": MAX_SEARCH_POSITIONS,
        "objective_admission": "unverified",
    }
    if not scene.require_ground_contact or scene.ground is None:
        return result | {"status": "unchecked_terrain"}
    if not scene.accepts_saved_position(start, scene.ground_profile):
        return result | {"status": "invalid_start"}
    try:
        route = route_to(scene, tuple(start), mission.action)
    except AssertionError:
        return result | {"status": "not_found_within_search"}
    endpoint = route[-1] if route else start
    return result | {
        "status": "route_found",
        "endpoint": list(endpoint),
        "steps": len(route),
        "endpoint_distance": dist(endpoint, mission.action.position),
        "path_length": sum((dist(first, second) for first, second in pairwise([start, *route])), 0.0),
    }


def main(argv=None):
    """Print one geometric reachability diagnostic as JSON.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario", type=Path, action="append", required=True, help="Local authored scenario TOML (repeat in order)"
    )
    parser.add_argument("--mission-id", type=int, required=True, help="Mission with a positional objective")
    parser.add_argument("--start", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"), help="Initial position")
    args = parser.parse_args(argv)
    try:
        result = inspect_reachability(args.scenario, args.mission_id, args.start)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
