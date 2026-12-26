#!/usr/bin/env python3
"""Build a catalog playtest progression profile from the Global JD level table."""

import argparse
import json
from copy import deepcopy
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from inspect_dungeon_catalog import read_table
from pwm.config.base import read_json_profile
from pwm.game.global_game import (
    MAX_EXPERIENCE,
    MAX_STAT,
    AutomaticProgression,
    parse_progression,
)

EARLY_PROFILE = Path(__file__).with_name("progression_profiles") / "global-17990-jd-conquest-early.json"


def catalog_experience(level_rows, level):
    """Return the exact native cost for leaving a saved character level.

    Args:
        level_rows: APK LevelUp rows indexed by current level.
        level: Current character level.

    Returns:
        Positive experience threshold stored for the current level.

    Raises:
        ValueError: The table does not supply a valid threshold.
    """
    needed = level_rows.get(level, {}).get("m_ExpNeed")
    if type(needed) is not int or not 1 <= needed <= MAX_EXPERIENCE:
        raise ValueError(f"LevelUp[{level}] requires a positive m_ExpNeed")
    return needed


def extend_catalog_progression(base, level_rows, maximum):
    """Extend a contiguous mounted curve and retain existing career transitions.

    Args:
        base: Loaded map's authored automatic progression profile.
        level_rows: APK LevelUp rows indexed by current level.
        maximum: New automatic level cap, also raising the advertised cap if needed.

    Returns:
        An independent progression profile with raw XP costs and the final authored
        stat increases carried forward for each profession.

    Raises:
        ValueError: The previous curve differs from the native table, a profession
            lacks a transition, or the requested cap cannot be reached.
    """
    if set(base) != {"automatic"}:
        raise ValueError("An extension requires an automatic progression profile")
    automatic = deepcopy(base["automatic"])
    parsed = AutomaticProgression.parse(automatic)
    current = parsed.max_auto_level
    if type(maximum) is not int or not current < maximum <= MAX_STAT or maximum not in level_rows:
        raise ValueError("The new automatic level cap must extend the existing catalog curve")
    costs = {level: catalog_experience(level_rows, level) for level in range(1, maximum)}
    early = set(range(1, current))
    if any(
        set(rules) != early or any(cost != costs[level] for level, (cost, _) in rules.items())
        for rules in parsed.rules.values()
    ):
        raise ValueError("Every profession must preserve all existing catalog XP thresholds")
    levels = automatic["levels"]
    increases = levels[str(current - 1)]["stat_increases_by_profession"]
    for level in range(current, maximum):
        levels[str(level)] = {"exp_required": costs[level], "stat_increases_by_profession": deepcopy(increases)}
    automatic.update(max_auto_level=maximum, server_level=max(parsed.server_level, maximum))
    AutomaticProgression.parse(automatic)
    return {"automatic": automatic}


def catalog_progression(level_rows, policy):
    """Build and validate every automatic transition below the configured cap.

    Args:
        level_rows: APK LevelUp rows indexed by current level.
        policy: One profession or a list of professions, level caps, stat defaults
            and an optional XP ceiling.

    Returns:
        A JSON-ready profile for the game server's automatic progression.

    Raises:
        ValueError: A policy value or a required APK threshold is invalid.
    """
    required = {"server_level", "max_auto_level", "default_stat_increases"}
    if not isinstance(policy, dict) or policy.keys() - {"max_xp_per_level"} not in (
        required | {"profession"},
        required | {"professions"},
    ):
        raise ValueError("Provide profession or professions, level limits and default stat increases")
    professions = [policy["profession"]] if "profession" in policy else policy["professions"]
    if (
        not isinstance(professions, list)
        or not professions
        or any(type(value) is not int or not 0 <= value <= MAX_STAT for value in professions)
        or len(set(professions)) != len(professions)
    ):
        raise ValueError("Expected distinct non-negative profession IDs")
    server, auto = policy["server_level"], policy["max_auto_level"]
    if (
        type(server) is not int
        or type(auto) is not int
        or not 1 < auto <= server <= MAX_STAT
        or server not in level_rows
    ):
        raise ValueError("Invalid automatic level cap or APK server level")

    ceiling = policy.get("max_xp_per_level", MAX_EXPERIENCE)
    if type(ceiling) is not int or not 1 <= ceiling <= MAX_EXPERIENCE:
        raise ValueError("Invalid XP ceiling")
    default = policy["default_stat_increases"]
    parse_progression({"1": {"exp_required": 1, "stat_increases": default}})

    early = read_json_profile(EARLY_PROFILE)["automatic"]["levels"]
    keys = [str(profession) for profession in professions]
    levels = {}
    for level in range(1, auto):
        needed = catalog_experience(level_rows, level)
        measured = early.get(str(level), {}).get("stat_increases_by_profession", {})
        levels[str(level)] = {
            "exp_required": min(needed, ceiling),
            "stat_increases_by_profession": {key: measured.get(key, default) for key in keys},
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
        policy = read_json_profile(args.policy)
        with ZipFile(args.apk) as apk:
            archive = UnityPy.load(apk.read(BUNDLE_PATH))
        rows, _ = read_table(archive, schema, "LevelUp", "JD")
        profile = catalog_progression(rows, policy)
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (AssertionError, BadZipFile, KeyError, OSError, ValueError) as error:
        parser.error(str(error) or "The APK level table does not match the schema")


if __name__ == "__main__":
    main()
