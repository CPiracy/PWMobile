"""Replay saved movement corrections against one local scene without starting the server."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options


def replay(scene, lines):
    """Count requests accepted in both directions with a restorable destination.

    Args:
        scene: Loaded scene using ground contact checks.
        lines: World log lines with JSON events and optional console output.

    Returns:
        Counts weighted by request frequency and the number of distinct moves.

    Raises:
        ValueError: The profile, log or selected corrections cannot be evaluated.
    """
    if not scene.require_ground_contact:
        raise ValueError("The scene must require ground contact")
    moves = Counter()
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
    if not moves:
        raise ValueError(f"No corrections for scene {scene.class_id}")
    forward = bidirectional = recoverable = 0
    for (start, end), count in moves.items():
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
