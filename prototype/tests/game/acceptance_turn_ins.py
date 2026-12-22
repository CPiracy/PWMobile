"""Compare committed turn-ins from one acceptance run with the loaded mission profile."""

import json
import os
from collections import Counter
from pathlib import Path

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import parse_missions


def turn_in_counts(paths):
    """Count successful mission events across separate scenario logs.

    Pytest progress dots can precede JSON when live capture is enabled.
    Role IDs may be reused in separate databases, so only mission IDs
    identify coverage across scenarios.

    Args:
        paths: Log files from one run of the same acceptance profile.

    Returns:
        Counts keyed by mission ID.

    Raises:
        ValueError: A turn-in record is malformed or a file is repeated.
        OSError: A log cannot be read.
    """
    counts = Counter()
    seen = set()
    for path in paths:
        path = path.resolve()
        if path in seen:
            raise ValueError(f"Duplicate acceptance log: {path.name}")
        seen.add(path)
        with path.open(encoding="utf-8") as source:
            for number, line in enumerate(source, 1):
                line = line.lstrip(". ")
                if not line.startswith("{") or "game_mission_turned_in" not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"{path.name}:{number}: invalid turn-in record") from error
                if event.get("event") == "game_mission_turned_in":
                    key = event.get("mission_id")
                    if type(key) is not int or key <= 0:
                        raise ValueError(f"{path.name}:{number}: invalid mission ID")
                    counts[key] += 1
    return counts


def test_configured_turn_ins():
    """Require the exact set of configured missions in successful turn-in logs."""
    files = ConfigFiles.load([Path(path) for path in os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)])
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    _, options = game_options(args)
    expected = set(parse_missions(options["quest"]))
    assert expected, "No configured missions"
    counts = turn_in_counts(Path(name) for name in os.environ["PWM_ACCEPTANCE_LOGS"].split(os.pathsep))
    print(f"Turn-ins: {counts.total()} events, {len(counts)} distinct missions, {len(expected)} configured")
    assert counts.keys() == expected, {
        "missing": sorted(expected - counts.keys()),
        "unexpected": sorted(counts.keys() - expected),
    }
