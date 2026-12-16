#!/usr/bin/env python3
"""Build a catalog playtest progression profile from the Global JD level table."""

import argparse
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from inspect_dungeon_catalog import read_table
from pwm.game.global_game import (
    MAX_EXPERIENCE,
    MAX_STAT,
    AutomaticProgression,
    parse_progression,
)

EARLY_PROFILE = (
    Path(__file__).with_name("progression_profiles")
    / "global-17990-jd-conquest-early.json"
)


def catalog_progression(level_rows, policy):
    """Build and validate every automatic transition below the configured cap.

    Args:
        level_rows: APK LevelUp rows indexed by current level.
        policy: Profession, level caps, stat defaults and an optional XP ceiling.

    Returns:
        A JSON-ready profile for the game server's automatic progression.

    Raises:
        ValueError: A policy value or a required APK threshold is invalid.
    """
    required = {
        "profession",
        "server_level",
        "max_auto_level",
        "default_stat_increases",
    }
    if not isinstance(policy, dict) or policy.keys() - {"max_xp_per_level"} != required:
        raise ValueError(
            "A progression policy requires a profession, level limits and default stat increases"
        )
    profession, server, auto = (
        policy[key] for key in ("profession", "server_level", "max_auto_level")
    )
    if (
        any(type(value) is not int for value in (profession, server, auto))
        or not 1 <= profession <= MAX_STAT
        or not 1 < auto <= server <= MAX_STAT
        or server not in level_rows
    ):
        raise ValueError("Invalid profession, automatic level cap or APK server level")

    ceiling = policy.get("max_xp_per_level", MAX_EXPERIENCE)
    if type(ceiling) is not int or not 1 <= ceiling <= MAX_EXPERIENCE:
        raise ValueError("Invalid XP ceiling")
    default = policy["default_stat_increases"]
    parse_progression({"1": {"exp_required": 1, "stat_increases": default}})

    early = json.loads(EARLY_PROFILE.read_text(encoding="utf-8"))["automatic"]["levels"]
    profession_key = str(profession)
    levels = {}
    for level in range(1, auto):
        needed = level_rows.get(level, {}).get("m_ExpNeed")
        if type(needed) is not int or not 1 <= needed <= MAX_EXPERIENCE:
            raise ValueError(f"LevelUp[{level}] requires a positive m_ExpNeed")
        increases = (
            early.get(str(level), {})
            .get("stat_increases_by_profession", {})
            .get(profession_key, default)
        )
        levels[str(level)] = {
            "exp_required": min(needed, ceiling),
            "stat_increases_by_profession": {profession_key: increases},
        }

    automatic = {"max_auto_level": auto, "server_level": server, "levels": levels}
    AutomaticProgression.parse(automatic)
    return {"automatic": automatic}


def main():
    """Read the APK and a local JSON policy and write a game progression profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apk", type=Path, required=True, help="Global APK with the JD table bundle"
    )
    parser.add_argument(
        "--schema", type=Path, required=True, help="Matching IL2CPP dump.cs"
    )
    parser.add_argument(
        "--policy", type=Path, required=True, help="Local progression policy JSON"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Local game progression profile JSON"
    )
    args = parser.parse_args()

    import UnityPy
    from probe_resources import BUNDLE_PATH

    try:
        schema = args.schema.read_text(encoding="utf-8-sig")
        policy = json.loads(args.policy.read_text(encoding="utf-8"))
        with ZipFile(args.apk) as apk:
            archive = UnityPy.load(apk.read(BUNDLE_PATH))
        rows, _ = read_table(archive, schema, "LevelUp", "JD")
        profile = catalog_progression(rows, policy)
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (AssertionError, BadZipFile, KeyError, OSError, ValueError) as error:
        parser.error(str(error) or "The APK level table does not match the schema")


if __name__ == "__main__":
    main()
