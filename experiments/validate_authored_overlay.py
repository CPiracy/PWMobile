"""Validate a compiled draft or reviewed mission documents as a temporary overlay on a base profile."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory

from pwm.config.acceptance import acceptance_gaps
from pwm.config.base import read_json_profile
from pwm.config.documents import ConfigFiles
from pwm.config.mission_rules import read_mission_rules
from pwm.config.scenario import resolve_scenario
from pwm.config.starter_missions import mission_documents
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import parse_missions


def append_profile(paths, path):
    """Append a generated document without changing the existing profile sources.

    Args:
        paths: Existing profile path, ordered path list or None.
        path: Temporary generated document.

    Returns:
        Ordered profile paths including the new document.
    """
    if paths is None:
        return [path]
    if isinstance(paths, list):
        return [*paths, path]
    return [paths, path]


def review_draft(directory):
    """Read reviewed TOML files and derive the intended additions from explicit selectors.

    Args:
        directory: Review directory containing rules.toml and rewards.toml.

    Returns:
        Draft documents and the mission IDs explicitly selected in the rules.

    Raises:
        ValueError: A reviewed document is malformed.
        OSError: A reviewed document cannot be read.
    """
    ((rules_path, rules),) = mission_documents(directory / "rules.toml", section="rules")
    ((_, rewards),) = mission_documents(directory / "rewards.toml", section="rewards")
    if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
        raise ValueError(f"{rules_path}: Expected an array of authored rule tables")
    return {
        "rules": rules,
        "fixed_rewards": rewards,
        "assigned_mission_ids": [rule.get("mission_id") for rule in rules],
    }


def validated_draft(directory, draft):
    """Write and validate the compiled rules and fixed rewards inside a temporary directory.

    Args:
        directory: Disposable directory for the two generated documents.
        draft: Decoded compiled rule, reward and assignment document.

    Returns:
        Temporary rule and reward paths, and expected new mission IDs.

    Raises:
        ValueError: Compiled rule identities or fixed reward keys are inconsistent.
    """
    if (
        not isinstance(draft, dict)
        or not isinstance(draft.get("rules"), list)
        or not isinstance(draft.get("fixed_rewards"), dict)
    ):
        raise ValueError("Expected a compiled draft with rules and fixed_rewards")
    assigned = draft.get("assigned_mission_ids")
    if (
        not isinstance(assigned, list)
        or not assigned
        or any(type(key) is not int or key <= 0 for key in assigned)
        or len(assigned) != len(set(assigned))
    ):
        raise ValueError("Expected distinct positive assigned mission IDs")
    rules_path = directory / "rules.json"
    rewards_path = directory / "rewards.json"
    try:
        rules_path.write_text(json.dumps(draft["rules"]), encoding="utf-8")
        rewards_path.write_text(json.dumps(draft["fixed_rewards"]), encoding="utf-8")
    except TypeError as error:
        raise ValueError(f"Invalid compiled draft value: {error}") from error
    rules = read_mission_rules(rules_path)
    expected = set(assigned)
    if {rule.mission_id for rule in rules.values()} != expected or len(rules) != len(assigned):
        raise ValueError("Compiled rule mission identities do not match assigned IDs")
    if any(rule.bonus_id is None and rule.fallback_reward is None for rule in rules.values()):
        raise ValueError("Missing bonus identity or fallback reward in compiled rules")
    bonuses = {str(rule.bonus_id) for rule in rules.values() if rule.bonus_id is not None}
    if unrelated := draft["fixed_rewards"].keys() - bonuses:
        raise ValueError(f"Unrelated compiled fixed rewards: {sorted(map(str, unrelated))}")
    return rules_path, rewards_path, expected


def reward_definition_totals(missions):
    """Sum fixed reward definitions for each added mission.

    Args:
        missions: Parsed mission profiles, including any reused rewards.

    Returns:
        Defined experience, silver, SkillSoul and item quantities without admission claims.
    """
    totals = {"experience": 0, "silver": 0, "skill_soul": 0}
    items = Counter()
    for mission in missions:
        totals["experience"] += mission.experience
        totals["silver"] += mission.silver
        totals["skill_soul"] += mission.skill_soul
        for item_id, quantity in mission.items:
            items[item_id] += quantity
    return totals | {"items": [{"item_id": key, "quantity": quantity} for key, quantity in sorted(items.items())]}


def updated_existing_routes(base, overlay):
    """Report changed prerequisite and automatic continuation links of existing missions.

    Args:
        base: Parsed missions from the existing profile.
        overlay: Parsed missions after applying the temporary overlay.

    Returns:
        Changed routes in mission ID order, with before and after definitions.
    """
    changes = []
    for key in sorted(base):
        before, after = (
            {"prerequisites": list(mission.prerequisites), "auto_accept_next": mission.auto_accept_next}
            for mission in (base[key], overlay[key])
        )
        if before != after:
            changes.append({"mission_id": key, "before": before, "after": after})
    return changes


def validate_overlay(profiles, draft):
    """Resolve the base and proposed overlay and check their exact mission delta.

    Args:
        profiles: Base profile TOML paths in normal launch order.
        draft: Decoded compiled draft or reviewed rules and fixed rewards.

    Returns:
        Draft validation status, configured mission counts and remaining acceptance gaps.

    Raises:
        ValueError: The base, compiled draft or overlay fails the local configuration checks.
        OSError: An existing base or draft input cannot be read.
    """
    files = ConfigFiles.load(profiles)
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    if args.game_profession_cdn_root is None or args.game_starter_rewards is None:
        raise ValueError("Base profile requires a numeric catalog and authored starter rewards")
    _, base_options = game_options(args)
    base = parse_missions(base_options.get("quest"))
    with TemporaryDirectory(prefix="pwm-authored-overlay-") as name:
        rules_path, rewards_path, expected = validated_draft(Path(name), draft)
        if overlap := base.keys() & expected:
            raise ValueError(f"Already configured missions in compiled draft: {sorted(overlap)}")
        overlay_args = copy(args)
        overlay_args.game_mission_rules = append_profile(args.game_mission_rules, rules_path)
        overlay_args.game_starter_rewards = append_profile(args.game_starter_rewards, rewards_path)
        scene, options = game_options(overlay_args)
        missions = parse_missions(options.get("quest"))
        added = missions.keys() - base.keys()
        if added != expected or base.keys() - missions.keys():
            raise ValueError(
                f"Unexpected compiled mission delta: missing {sorted(expected - added)}, "
                f"unexpected {sorted(added - expected)}, removed {sorted(base.keys() - missions.keys())}"
            )
        gaps = acceptance_gaps(
            scene,
            options,
            economy=files.model.economy,
            loot=files.model.loot,
            mission_root=args.game_profession_cdn_root,
            scene_root=args.game_profession_cdn_root,
            require_trade_catalogs=True,
        )
    return {
        "status": "draft_validated",
        "validation_scope": "loader_and_static_acceptance",
        "base_configured_missions": len(base),
        "overlay_configured_missions": len(missions),
        "added_mission_ids": sorted(added),
        "updated_existing_routes": updated_existing_routes(base, missions),
        "added_reward_definition_totals": reward_definition_totals(missions[key] for key in added),
        "remaining_acceptance_gap_count": len(gaps),
        "remaining_acceptance_gaps": gaps,
    }


def main(argv=None):
    """Read the selected local profiles and draft and print one overlay validation report.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Base TOML in launch order")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--compiled-draft", type=Path, help="Local authoring compiler JSON")
    source.add_argument("--review-dir", type=Path, help="Reviewed rules.toml and rewards.toml directory")
    args = parser.parse_args(argv)
    try:
        draft = (
            review_draft(args.review_dir)
            if args.review_dir is not None
            else read_json_profile(args.compiled_draft, encoding="utf-8-sig")
        )
        with redirect_stdout(sys.stderr):
            report = validate_overlay(args.profile, draft)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
