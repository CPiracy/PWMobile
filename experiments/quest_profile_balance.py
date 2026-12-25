"""Compare quest-only progression bounds for composed server profiles."""

import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

from attach_quest_dialogues import load_profile
from pwm.config.mission_access import MissionAccess
from pwm.game.global_missions import parse_missions
from quest_access_paths import plan_history, prove
from quest_progression_routes import level_capacity
from quest_xp_budget import live_progression_bound
from quest_xp_supply import mission_numeric_gate, xp_profile_id


def profile_balance(missions, settings):
    """Measure one-time XP and possible turn-ins from level one for each creation model.

    The configured progression costs and positive prerequisites constrain the
    bound. A path need not be physically playable. Separate explicit choices
    cannot share rewards, while common negative conditions remain optimistic.
    """
    capacity = level_capacity(
        settings.get("progression"),
        settings.get("level_gate"),
        settings.get("starting_stats"),
        settings.get("creation_models"),
        missions,
    )
    for model, state in capacity["models"].items():
        state["quest_xp_bound"] = None
        if state["reason"] != "starting_stats_missing":
            state["quest_xp_bound"] = live_progression_bound(
                missions,
                state["experience_thresholds"],
                int(model.split(":")[0]),
                state["unconditional_level"],
                include_candidates=True,
            )
    return {
        "scope": "Positive quest conditions and configured level costs. Excludes outside XP, repeated awards, "
        "conditional level changes, inventory, terrain and action availability.",
        "mission_ids": sorted(missions),
        **capacity,
    }


def compare_profiles(previous, current):
    """Find changes in mounted IDs, optimistic XP and possible missions per creation model."""
    before_ids, after_ids = set(previous["mission_ids"]), set(current["mission_ids"])
    before, after = previous["models"], current["models"]
    models = {}
    for model in sorted(before.keys() | after.keys()):
        old_bound = before.get(model, {}).get("quest_xp_bound")
        new_bound = after.get(model, {}).get("quest_xp_bound")
        old = set((old_bound or {}).get("candidate_missions", ()))
        new = set((new_bound or {}).get("candidate_missions", ()))
        models[model] = {
            "gained_candidates": sorted(new - old),
            "lost_candidates": sorted(old - new),
            "experience_delta": new_bound["experience"] - old_bound["experience"] if old_bound and new_bound else None,
        }
    return {
        "added_missions": sorted(after_ids - before_ids),
        "removed_missions": sorted(before_ids - after_ids),
        "models": models,
    }


def profile_gates(missions):
    """Project mounted positive and negative history conditions into the path planner."""
    gates, alternatives, conflicts = {}, {}, set()
    for key, mission in missions.items():
        minimum, jobs = mission_numeric_gate(mission)
        if jobs is not None and not jobs:
            conflicts.add(key)
            continue
        access = mission.access or MissionAccess()
        required, excluded = set(access.all_of), set(access.excluded) | set(mission.excluded_missions)
        if mission.copy_scene is not None:
            excluded.update(mission.copy_scene.excluded_missions)
        if mission.choice_prerequisite is not None:
            required.add(mission.choice_prerequisite)
            excluded.update(set(missions[mission.choice_prerequisite].choice or ()) - {key})
        gates[key] = MissionAccess(
            min_level=minimum,
            professions=tuple(sorted(jobs or ())),
            any_of=mission.prerequisites,
            all_of=tuple(sorted(required)),
            excluded=tuple(sorted(excluded)),
        )
        if access.any_of:
            alternatives[key] = (access.any_of,)
    return gates, alternatives, conflicts


def target_histories(missions, models, targets):
    """Trace serial admission witnesses at the modeled level and flag external actions."""
    gates, alternatives, conflicts = profile_gates(missions)
    histories = {}
    for model, state in models.items():
        profession = int(model.split(":")[0])
        bound = state["quest_xp_bound"]
        histories[model] = rows = {}
        for key in targets:
            if key not in missions or key in conflicts or bound is None:
                reason = (
                    "not_configured"
                    if key not in missions
                    else "profession_conflict"
                    if key in conflicts
                    else state["reason"]
                )
                rows[key] = {"reason": reason}
                continue
            path = plan_history(gates, key, profession, bound["level"], additional_choices=alternatives)
            if path.reason:
                rows[key] = {"reason": path.reason, "unresolved_parents": list(path.missing)}
                continue
            steps = [missions[stage] for stage in path.steps]
            minimum = prove(gates, path.steps, profession, additional_choices=alternatives)
            rows[key] = {
                "minimum_level": minimum,
                "experience_threshold": state["experience_thresholds"][minimum],
                "turn_ins": list(path.steps),
                "scene_classes": [step.scene_class for step in steps],
                "client_accepts": {
                    step.mission_id: step.client_accept.logic_id for step in steps if step.client_accept
                },
                "automatic_follow_ups": {
                    step.mission_id: step.auto_accept_next for step in steps if step.auto_accept_next
                },
            }
    return {
        "scope": "Serial admission conditions at the optimistic level. A witness still needs action and XP evidence.",
        "models": histories,
    }


def read_balance(paths, targets=()):
    """Resolve launch documents exactly as loaded and identify the audited profile."""
    with redirect_stdout(sys.stderr):
        _, scene, settings = load_profile(paths)
    missions = parse_missions(settings.get("quest") or None)
    result = {"profile_id": xp_profile_id(scene, settings), **profile_balance(missions, settings)}
    if targets:
        result["target_histories"] = target_histories(missions, result["models"], targets)
    return result


def main(argv=None):
    """Print the composed profile audit and, optionally, the difference to an earlier profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Current launch document in order")
    parser.add_argument("--baseline-profile", type=Path, action="append", help="Previous launch document in order")
    parser.add_argument("--target", type=int, action="append", default=[], help="Quest ID for an admission witness")
    args = parser.parse_args(argv)
    if any(key <= 0 for key in args.target):
        parser.error("--target requires a positive quest ID")
    try:
        report = read_balance(args.profile, args.target)
        if args.baseline_profile:
            baseline = read_balance(args.baseline_profile, args.target)
            report["comparison"] = {"baseline_profile_id": baseline["profile_id"], **compare_profiles(baseline, report)}
            if args.target:
                report["comparison"]["baseline_target_histories"] = baseline["target_histories"]
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
