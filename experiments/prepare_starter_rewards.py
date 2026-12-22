#!/usr/bin/env python3
"""Export selected starter rewards from user-provided decoded local tables."""

import argparse
import json
from pathlib import Path

from build_global_quest_reward_profile import fixed_rewards

from pwm.config.base import read_json_profile
from pwm.config.mission_catalog import localized_rows


def starter_rewards(root, professions, bonuses):
    """Resolve the requested starter mission and bonus references.

    Args:
        root: Localized table root supplied by the operator.
        professions: Profession IDs to include, with zero permitted.
        bonuses: Decoded local MisBonus rows keyed by decimal ID strings.

    Returns:
        Fixed rewards keyed by bonus ID, without unrelated source records.

    Raises:
        ValueError: A requested profession, reference or bonus row is invalid.
    """
    if not professions or any(type(job) is not int or not 0 <= job < 2**31 for job in professions):
        raise ValueError("Expected nonnegative profession IDs")
    if not isinstance(bonuses, dict):
        raise ValueError("Expected decoded MisBonus rows keyed by bonus ID")
    jobs = localized_rows(root, "ProfessionConfig_Com", set(professions), ("XinShouMisId",))
    ids = {int(row["XinShouMisId"]) for row in jobs.values()}
    if any(not 0 < mission_id < 2**31 for mission_id in ids):
        raise ValueError("Starter mission references must be positive IDs")
    missions = localized_rows(root, "MisBase", ids, ("BonusID",))
    bonus_ids = {int(row["BonusID"]) for row in missions.values()}
    result = {}
    for bonus_id in sorted(bonus_ids):
        if not 0 < bonus_id < 2**31:
            raise ValueError(f"Invalid starter bonus ID {bonus_id}")
        key = str(bonus_id)
        row = bonuses.get(key)
        if not isinstance(row, dict):
            raise ValueError(f"Missing or invalid MisBonus[{bonus_id}]")
        try:
            result[key] = fixed_rewards(bonus_id, row)
        except (KeyError, TypeError) as error:
            raise ValueError(f"Incomplete or invalid MisBonus[{bonus_id}]") from error
    return result


def main(argv=None):
    """Write the selected rewards to a local JSON file.

    Args:
        argv: Optional command-line arguments for the local exporter.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdn-root", type=Path, required=True, help="Root of local localized tables")
    parser.add_argument(
        "--bonus-rows",
        type=Path,
        required=True,
        help="JSON object of decoded local MisBonus rows",
    )
    parser.add_argument(
        "--profession",
        type=int,
        action="append",
        required=True,
        help="Profession ID; repeat to select more",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Local fixed-reward JSON for the server",
    )
    args = parser.parse_args(argv)
    try:
        if args.bonus_rows.resolve() == args.output.resolve():
            raise ValueError("Use a separate output file")
        bonuses = read_json_profile(args.bonus_rows, encoding="utf-8-sig")
        rewards = starter_rewards(args.cdn_root, args.profession, bonuses)
        args.output.write_text(json.dumps(rewards, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
