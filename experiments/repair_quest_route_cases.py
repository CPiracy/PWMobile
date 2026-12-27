"""Reapply reviewed route and contact rules to an already composed world."""

import argparse
import json
from pathlib import Path

from attach_quest_route_cases import attach
from pwm.config.base import read_profile_document

PACKS = Path(__file__).resolve().parents[1] / "prototype/config/acceptance"


def route_repairs(cases):
    """Select the changed authored missions and declare their installed predecessors.

    Args:
        cases: Selected correction IDs.

    Returns:
        The subset accepted by the route composer.
    """
    missions = []
    if 4777 in cases:
        trail = read_profile_document(PACKS / "quest-trail-cases.toml")
        missions.extend(
            row for row in trail["missions"] if row["mission_id"] in (4776, 4777)
        )
    return {
        "missions": missions,
        "replacements": [
            {
                "mission_id": row["mission_id"],
                "scene_class": row["scene_class"],
                "prerequisites": [row["prerequisite_id"]],
            }
            for row in missions
        ],
    }


def main():
    """Compile the selected repairs against mounted route and support layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, action="append", required=True, help="World owner first"
    )
    parser.add_argument(
        "--case",
        type=int,
        action="append",
        choices=(4777,),
        help="Defaults to all repairs",
    )
    for option in ("apk", "schema", "world-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path)
    args = parser.parse_args()
    outputs = {
        "world": args.world_output.resolve(),
        "bag": None,
        "combat": args.combat_output.resolve() if args.combat_output else None,
    }
    result = attach(
        [path.resolve() for path in args.config],
        route_repairs(args.case or (4777,)),
        args.apk,
        args.schema,
        outputs,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
