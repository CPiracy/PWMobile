"""Check a recovery point or replay movement corrections without starting the server."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from pwm.config.documents import ConfigFiles
from pwm.config.recovery import inspect_point, valid_return
from pwm.config.scenario import resolve_scenario
from pwm.config.starter_missions import localized_rows
from pwm.config.world import game_options, parse_options


def check_safe_point(scene, root):
    """Check the catalog recovery coordinates against the available ground layers.

    Args:
        scene: Loaded scene with ground contact checks.
        root: Mounted CDN with localized scene tables.

    Returns:
        Source coordinates, projected position, restoration checks and
        reversible half-unit steps to restorable neighbors.

    Raises:
        ValueError: Missing or ambiguous data prevents a unique projection.
        OSError: A scene table cannot be read.
    """
    if root is None or not scene.require_ground_contact:
        raise ValueError("A mounted CDN and checked ground are required")
    columns = ("Safe_x", "Safe_y", "Safe_z")
    row = localized_rows(root, "SceneClass", {scene.class_id}, columns)[scene.class_id]
    source = tuple(float(row[key]) for key in columns)
    if not all(math.isfinite(value) for value in source):
        raise ValueError("Invalid safe coordinates")
    return inspect_point(scene, source, catalog=True)


def replay(scene, lines):
    """Count requests accepted in both directions with a restorable destination.

    Args:
        scene: Loaded scene using ground contact checks.
        lines: World log lines with JSON events and optional console output.

    Returns:
        Counts weighted by request frequency and the number of distinct moves.
        Recorded slides are separate from refused requests. Slide candidates
        count historical refusals with a walkable projection on this terrain.
        Runs count consecutive refusals at the same origin per role and instance.
        An anonymous log is treated as one role. Saves and scene assignments reset runs.
        Return counts simulate grounded replies at float32 precision. They
        are independent of whether the original requested move was legal.

    Raises:
        ValueError: The profile, log or selected corrections cannot be evaluated.
    """
    if not scene.require_ground_contact:
        raise ValueError("The scene must require ground contact")
    moves = Counter()
    recorded = Counter()
    runs = {}
    repeated = longest = recorded_slides = 0
    for number, line in enumerate(lines, 1):
        if not line.lstrip().startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f"Invalid world event on line {number}") from None
        role = event.get("role_id")
        kind = event.get("event")
        if kind not in ("game_scene_assigned", "game_position_saved", "game_position_rejected", "game_wall_slide"):
            continue
        if role is not None and type(role) is not int:
            raise ValueError(f"Invalid role on line {number}")
        if kind == "game_wall_slide" and event.get("scene") == scene.class_id:
            recorded_slides += 1
        if kind != "game_position_rejected":
            runs.pop(role, None)
            continue
        if event.get("scene") != scene.class_id:
            runs.pop(role, None)
            continue
        start, end = event.get("corrected_to"), event.get("position")
        for point in (start, end):
            if (
                not isinstance(point, list)
                or len(point) != 3
                or not all(type(x) in (float, int) and math.isfinite(x) for x in point)
            ):
                raise ValueError(f"Invalid movement on line {number}")
        origin = event.get("instance"), tuple(start)
        previous, length = runs.get(role, (None, 0))
        length = length + 1 if origin == previous else 1
        runs[role] = origin, length
        if length == 2:
            repeated += 1
        longest = max(longest, length)
        moves[tuple(start), tuple(end)] += 1
        if (reply := event.get("correction_cm")) is not None:
            if (
                not isinstance(reply, list)
                or len(reply) != 3
                or not all(type(v) is int and -(2**31) <= v < 2**31 for v in reply)
            ):
                raise ValueError(f"Invalid correction on line {number}")
            recorded[tuple(start), tuple(reply)] += 1
    if not moves and not recorded_slides:
        raise ValueError(f"No corrections for scene {scene.class_id}")
    invalid_nearest = invalid_ground = 0
    forward = bidirectional = recoverable = slide_candidates = 0
    for (start, end), count in moves.items():
        nearest = tuple(round(v * 100) for v in start)
        ground = scene.ground_correction(start)
        nearest_ok = valid_return(scene, start, nearest)
        if not nearest_ok:
            invalid_nearest += count
        ground_ok = nearest_ok if ground == nearest else valid_return(scene, start, ground)
        if not ground_ok:
            invalid_ground += count
        if not scene.accepts_move(start, end):
            if scene.wall_slide(start, end) is not None:
                slide_candidates += count
            continue
        forward += count
        if scene.accepts_move(end, start):
            bidirectional += count
            if scene.accepts_saved_position(end, scene.ground_profile):
                recoverable += count
    return dict(
        scene=scene.class_id,
        requests=moves.total(),
        distinct_moves=len(moves),
        repeated_correction_runs=repeated,
        longest_correction_run=longest,
        forward=forward,
        slide_candidates=slide_candidates,
        recorded_slides=recorded_slides,
        bidirectional=bidirectional,
        recoverable=recoverable,
        invalid_nearest_returns=invalid_nearest,
        invalid_ground_returns=invalid_ground,
        recorded_returns=recorded.total(),
        invalid_recorded_returns=sum(
            count for (start, reply), count in recorded.items() if not valid_return(scene, start, reply)
        ),
    )


def main():
    """Load the selected profile and print the requested terrain check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="Local TOML file, repeatable")
    parser.add_argument("--scene", type=int, required=True, help="Scene class to check")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--log", type=Path, help="Path to a local world log")
    mode.add_argument("--check-safe-point", action="store_true", help="Check the mounted scene recovery point")
    args = parser.parse_args()
    _, options = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(ConfigFiles.load(args.config)),
    )
    primary, settings = game_options(options)
    scenes = (primary, *settings.get("extra_scenes", ()))
    scene = next((entry for entry in scenes if entry.class_id == args.scene), None)
    if scene is None:
        parser.error(f"Scene {args.scene} is missing from this profile")
    if args.check_safe_point:
        print(json.dumps(check_safe_point(scene, options.game_profession_cdn_root)))
        return
    with args.log.open(encoding="utf-8-sig") as lines:
        print(json.dumps(replay(scene, lines)))


if __name__ == "__main__":
    main()
