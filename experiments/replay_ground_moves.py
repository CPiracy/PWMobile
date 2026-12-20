"""Replay saved movement corrections against one local scene without starting the server."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.navigation import wire_height


def valid_return(scene, start, centimetres):
    """Check that the client can reach and persist a decoded correction.

    Args:
        scene: Loaded terrain profile.
        start: Authoritative position before correction.
        centimetres: Integer coordinates sent or simulated for the client.

    Returns:
        Whether the decoded position supports movement and a subsequent login.
    """
    point = tuple(wire_height(v / 100) for v in centimetres)
    return scene.accepts_move(start, point) and scene.accepts_saved_position(point, scene.ground_profile)


def replay(scene, lines):
    """Count requests accepted in both directions with a restorable destination.

    Args:
        scene: Loaded scene using ground contact checks.
        lines: World log lines with JSON events and optional console output.

    Returns:
        Counts weighted by request frequency and the number of distinct moves.
        Return counts simulate grounded replies at float32 precision. They
        are independent of whether the original requested move was legal.

    Raises:
        ValueError: The profile, log or selected corrections cannot be evaluated.
    """
    if not scene.require_ground_contact:
        raise ValueError("The scene must require ground contact")
    moves = Counter()
    recorded = Counter()
    for number, line in enumerate(lines, 1):
        if not line.lstrip().startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f"Invalid world event on line {number}") from None
        if event.get("event") != "game_position_rejected" or event.get("scene") != scene.class_id:
            continue
        start, end = event.get("corrected_to"), event.get("position")
        for point in (start, end):
            if (
                not isinstance(point, list)
                or len(point) != 3
                or not all(type(x) in (float, int) and math.isfinite(x) for x in point)
            ):
                raise ValueError(f"Invalid movement on line {number}")
        moves[tuple(start), tuple(end)] += 1
        if (reply := event.get("correction_cm")) is not None:
            if (
                not isinstance(reply, list)
                or len(reply) != 3
                or not all(type(v) is int and -(2**31) <= v < 2**31 for v in reply)
            ):
                raise ValueError(f"Invalid correction on line {number}")
            recorded[tuple(start), tuple(reply)] += 1
    if not moves:
        raise ValueError(f"No corrections for scene {scene.class_id}")
    invalid_nearest = invalid_ground = 0
    forward = bidirectional = recoverable = 0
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
        forward=forward,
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
    """Load the selected profile and print aggregate movement counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="Local TOML file, repeatable")
    parser.add_argument("--scene", type=int, required=True, help="Scene class to check")
    parser.add_argument("--log", type=Path, required=True, help="Path to a local world log")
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
    with args.log.open(encoding="utf-8-sig") as lines:
        print(json.dumps(replay(scene, lines)))


if __name__ == "__main__":
    main()
