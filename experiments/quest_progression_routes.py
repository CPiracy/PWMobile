"""Report prepared rank milestones and actual configured role-level capacity."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from audit_mission_limits import (
    compare_base,
    limit_fields,
    load_tables,
    mounted_rows,
    parent_relation,
)
from compile_quest_access import EXTRA_FIELDS, GROUPS, valid_slots
from compile_quest_balance import BalancePlan
from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    predecessor_links,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_cultivation import cultivation_fact_met
from pwm.config.mission_levels import read_personal_level_sources
from pwm.config.mission_rank_routes import (
    RankRoutePolicy,
    read_rank_routes,
    resolve_trial_rank,
)
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_cultivation import CultivationRanks
from pwm.game.global_game import (
    ManualLevelGate,
    grow_role,
    parse_cultivation,
    parse_starting_stats,
    progression_rules,
)
from pwm.game.global_missions import parse_mission, parse_missions


def review_limit(embedded, mounted, limit, branches, checks, *, incoming=None):
    """Retain independently audited admission conditions and the actual raw level."""
    if (
        not embedded
        or not mounted
        or not limit
        or not checks
        or compare_base(embedded, mounted, branches)
        or embedded.get("m_LimitID") != limit.get("m_Id")
        or limit.get("m_Id") != checks.get("limit_id")
    ):
        return {"verified": False, "blocked": ["limit_reference_mismatch"]}
    groups = {
        name: [key for key in limit.get(field, ()) if key > 0]
        for name, field in (
            ("any_of", "m_PreMisIDOr"),
            ("all_of", "m_PreMisIDAnd"),
            ("excluded", "m_PreMisIDNot"),
        )
    }
    if incoming is not None and parent_relation(
        set(incoming), set(groups["any_of"]) | set(groups["all_of"])
    ) != checks.get("relation"):
        return {"verified": False, "blocked": ["limit_parent_relation_mismatch"]}
    blocked = checks.get("blocked")
    if not isinstance(blocked, list):
        return {"verified": False, "blocked": ["limit_review_missing"]}
    fields = limit_fields(limit)
    raw_blocked = fields.keys() & EXTRA_FIELDS
    if not valid_slots(limit):
        raw_blocked.add("malformed_condition")
    if limit.get("m_IsLoop") not in (-1, 0):
        raw_blocked.add("IsLoop")
    if any(
        field.removeprefix("m_")
        not in GROUPS.keys() | EXTRA_FIELDS | {"Id", "LowLevel", "ProfessionID", "RaceID", "IsLoop"}
        for field in limit
    ):
        raw_blocked.add("unknown_condition")
    if raw_blocked - set(blocked):
        return {"verified": False, "blocked": ["limit_review_mismatch", *sorted(raw_blocked)]}
    record = {
        "verified": True,
        "source": "MisLimit+admission-checks",
        "limit_id": limit["m_Id"],
        "min_level": limit.get("m_LowLevel"),
        "camp": limit.get("m_Camp"),
        "is_loop": limit.get("m_IsLoop"),
        "blocked": blocked,
        "relation": checks.get("relation"),
        "conditions": fields,
        **groups,
    }
    if not blocked:
        access = checks.get("access", {})
        if access.get("min_level") != record["min_level"] or any(
            sorted(access.get(name, [])) != sorted(values) for name, values in groups.items()
        ):
            record.update(verified=False, blocked=["limit_review_mismatch"])
        else:
            record["professions"] = access.get("professions", [])
    return record


def read_admissions(root, apk, schema, ids, catalog, checks):
    """Check the existing admission audit against the matching offline numeric limits."""
    decoded = load_tables(apk, schema, ("MisBase", "MisLimit"))
    bases, limits = (decoded[table][0] for table in ("MisBase", "MisLimit"))
    mounted = mounted_rows(root, schema, ids)
    incoming = predecessor_links(catalog, ids)
    return {
        key: review_limit(
            bases.get(key),
            mounted.get(key),
            limits.get(bases.get(key, {}).get("m_LimitID")),
            catalog.get(key, (False, {}, None))[1],
            checks.get(str(key)),
            incoming=incoming[key],
        )
        for key in sorted(ids)
    }


def _model_capacity(profession, initial, automatic, manual, gate):
    """Simulate the existing stat update for contiguous table transitions only."""
    if initial is None:
        return {"maximum": 1, "unconditional_level": 1, "reason": "starting_stats_missing"}
    role = dict(initial, level=1)
    ascensions = automatic.ascension_gates if automatic else {}
    unconditional, experience = 1, 0
    thresholds = {1: 0}
    reason = "transition_missing"
    conditional = False
    while True:
        level = role["level"]
        if automatic is not None and level >= (gate.server_level if gate else automatic.server_level):
            reason = "server_level_cap"
            break
        ceiling = gate.max_auto_level if gate else automatic.max_auto_level if automatic else 1
        rule = automatic.rules.get(profession, {}).get(level) if automatic is not None and level < ceiling else None
        if rule is None:
            if gate is not None and level != gate.max_auto_level:
                break
            rule = manual.get(level)
            if rule is None:
                break
            conditional = gate is not None
        updated = grow_role(dict(role, experience=rule[0]), rule)
        if updated is None:
            reason = "stat_limit"
            break
        role = updated
        experience += rule[0]
        thresholds[role["level"]] = experience
        if conditional:
            reason = "manual_gate_unverified"
            break
        if unconditional == level and level not in ascensions:
            unconditional = role["level"]
    return {
        **({"ascension_gates": dict(ascensions)} if ascensions else {}),
        "maximum": role["level"],
        "unconditional_level": unconditional,
        "experience_to_maximum": experience,
        "experience_thresholds": thresholds,
        "reason": reason,
    }


def level_capacity(progression, gate_profile, stats_profile, models, missions):
    """Calculate structural progression capacity from the actual rules and starting stats.

    Args:
        progression: Configured automatic and manual level transition rules.
        gate_profile: Optional authored manual level gate.
        stats_profile: Starting role stats keyed by profession and sex.
        models: Creation models included in the resolved profile.
        missions: Parsed configured missions for validating a manual gate.

    Returns:
        Per-model upper bounds and the optional conditional gate, without granting XP.
    """
    automatic, manual = progression_rules(progression)
    gate = ManualLevelGate.parse(gate_profile, manual, missions)
    stats = parse_starting_stats(stats_profile)
    models = sorted(models if models is not None else stats.keys())
    return {
        "models": {
            f"{job}:{sex}": _model_capacity(job, stats.get((job, sex)), automatic, manual, gate) for job, sex in models
        },
        "manual_gate": {
            "required_mission": gate.required_mission,
            "unlock_time": gate.unlock_time,
            "max_auto_level": gate.max_auto_level,
        }
        if gate
        else None,
        "server_level": gate.server_level if gate else automatic.server_level if automatic else None,
    }


def level_requirement(target, capacity):
    """Compare a required role level to configured capacity, keeping XP supply unproven."""
    models = capacity["models"]
    if type(target) is not int or target < 1:
        return {"target": target, "possible_models": [], "conditional_models": [], "reason": "role_level_unverified"}
    possible = sorted(
        key for key, row in models.items() if row["maximum"] >= target and row["reason"] != "starting_stats_missing"
    )
    conditional = [key for key in possible if models[key]["unconditional_level"] < target]
    reason = (
        "level_capacity_unverified"
        if not models
        else "level_unreachable"
        if not possible
        else "manual_gate_unverified"
        if possible == conditional
        else "xp_supply_unverified"
    )
    return {
        "target": target,
        "possible_models": possible,
        "conditional_models": conditional,
        "blocked_models": sorted(models.keys() - set(possible)),
        "reason": reason,
    }


def inspect_contact_ground(contacts, scenes):
    """Check only exact raw supported contacts, never replacing a flight with walking."""
    result = {}
    for label, contact in contacts.items():
        if contact["scene_id"] <= 0 or contact["npc_id"] <= 0:
            continue
        scene, point = scenes.get(contact["scene_id"]), contact["position"]
        if contact["flight"] != 0:
            reason = "flight_required" if contact["flight"] == 1 else "movement_unverified"
        elif scene is None:
            reason = "scene_unconfigured"
        elif not scene.require_ground_contact or scene.ground is None:
            reason = "ground_unverified"
        elif (
            scene.ground.in_water(point)
            or not scene.ground.on_surface(point)
            or not scene.accepts_entry_position(point, scene.ground_profile)
        ):
            reason = "unsupported_contact_ground"
        else:
            reason = None
        result[label] = {"reason": reason, "scene_id": contact["scene_id"], "npc_id": contact["npc_id"]}
    return result


def compile_rank_report(key, route, trial_rank, radius, scenes, capacity, reward):
    """Build an approved rank report only from matching earned-state and NPC evidence.

    Args:
        key: Mission ID being released.
        route: Prepared rank route with verified source and admission evidence.
        trial_rank: Verified source correspondence for the configured trial, or None.
        radius: Explicitly authored NPC proximity radius.
        scenes: Available gameplay scenes by class ID.
        capacity: Structural role-level capacity for each creation model.
        reward: Fixed locally authored milestone payout.
    Returns:
        A validated executable profile or None, and all outstanding blockers.
    """
    blocked = set(route["blocked"])
    if trial_rank is not None and cultivation_fact_met(
        route["binding"],
        rank_id=trial_rank["rank_id"],
        camp=trial_rank["camp"],
        level=trial_rank["milestone_level"],
    ):
        blocked.discard("cultivation_state_unavailable")
    else:
        blocked.add("cultivation_state_unavailable")
    contact = route["contacts"].get("report")
    ground = inspect_contact_ground(route["contacts"], scenes)
    blocked.update(record["reason"] for record in ground.values() if record["reason"])
    scene = scenes.get(contact["scene_id"]) if contact else None
    if (
        scene is None
        or scene.arrival_only
        or not scene.supports_public_return
        or sum(npc.data_id == contact["npc_id"] and npc.position == tuple(contact["position"]) for npc in scene.npcs)
        != 1
    ):
        blocked.add("rank_report_npc_unconfigured")
    admission = route["admission"]
    profession_ids = set(admission.get("professions", ()))
    models = {
        name: model
        for name, model in capacity["models"].items()
        if not profession_ids or int(name.split(":")[0]) in profession_ids
    }
    threshold = route["required_role_level"]
    if trial_rank is not None:
        trial_professions = set(trial_rank.get("trial_professions", ()))
        if trial_professions and any(int(name.split(":")[0]) not in trial_professions for name in models):
            blocked.add("rank_trial_profession_unreachable")
        if threshold is not None:
            threshold = max(threshold, trial_rank.get("trial_min_role_level", 1))
    level = level_requirement(threshold, {"models": models})
    if level["target"] != 1 or not level["possible_models"]:
        blocked.add(level["reason"])
    if level.get("blocked_models"):
        blocked.add("level_unreachable_for_model")
    if reward is None or reward.experience or type(route.get("bonus_id")) is not int or route["bonus_id"] < -1:
        blocked.add("rank_report_reward_unverified")
    if type(route.get("can_abandon")) is not bool:
        blocked.add("rank_report_abandonment_unverified")
    if route["author_mode"] != "direct_npc_rank_report":
        blocked.add("unapproved_rank_report")
    if blocked:
        return None, blocked
    access = {"min_level": route["required_role_level"]}
    for name in ("all_of", "any_of", "excluded", "professions"):
        if values := admission.get(name):
            access[name] = values
    profile = {
        "mission_id": key,
        "scene_class": contact["scene_id"],
        "npc": {
            "data_id": contact["npc_id"],
            "position": contact["position"],
            "radius": radius,
        },
        "action": {
            "reach_cultivation": trial_rank["milestone_level"],
            "cultivation_trial_id": trial_rank["mission_id"],
        },
        "prerequisite_id": route["parent"],
        "access": access,
        "can_abandon": route["can_abandon"],
        **reward.model_dump(exclude_none=True),
    }
    parse_mission(profile, None)
    return profile, blocked


def progression_report(root, plan, primary, settings, policy, admissions, *, level_batch=None):
    """Combine prepared rank reports and level objectives with the actual profile capacity."""
    missions = parse_missions(settings.get("quest") or None)
    scenes = {scene.class_id: scene for scene in (primary, *settings.get("extra_scenes", ()))}
    catalog = read_mission_links(root)
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    if len(goals) != sum(len(goal.ids) for goal in plan.goals):
        raise ValueError("Duplicate progression goal")
    capacity = level_capacity(
        settings.get("progression"),
        settings.get("level_gate"),
        settings.get("starting_stats"),
        settings.get("creation_models"),
        missions,
    )
    configured_cultivation = settings.get("cultivation")
    parsed_cultivation = parse_cultivation(configured_cultivation, missions)
    rank_graph = isinstance(parsed_cultivation, CultivationRanks)
    trial, trial_target = (None, None) if rank_graph else parsed_cultivation
    trial_rank = resolve_trial_rank(root, policy, trial, trial_target, missions)
    cultivation = {
        "trial_mission_id": trial,
        "trial_target_level": trial_target,
        "rank_source": "trial_limit+XiuZhenLevelUp" if trial_rank else None,
        "camp_source": "XiuZhenLevel" if trial_rank else None,
        "earned_rank_binding": trial_rank,
        "practice_override_ignored": True,
        "earned_trial_source": "completed_mission" if trial or rank_graph else None,
        **({"authored_ranks": configured_cultivation["ranks"]} if rank_graph else {}),
    }
    rank_ids = {key for key, goal in goals.items() if goal.kind == "cultivation_rank"}
    level_ids = {key for key, goal in goals.items() if goal.kind == "reach_level"}
    ranks = read_rank_routes(
        root,
        rank_ids,
        policy=policy,
        admissions=admissions,
        configured=set(missions),
        catalog=catalog,
        fallback={int(key): rank for key, rank in plan.cultivation_fallback.items() if int(key) in rank_ids},
    )
    releases = {int(key): radius for key, radius in policy.released_reports.items()}
    if releases.keys() - rank_ids or releases.keys() & missions.keys():
        raise ValueError("Rank report releases must select reserved rank goals")
    compiled = []
    reward_by_bonus, conflicting_bonuses = {}, set()
    if releases:
        mounted = read_mission_server_rows(root)
        for key, goal in goals.items():
            bonus = int(mounted.get(key, {}).get("BonusID", -1))
            if bonus > 0:
                reward = plan.payouts.get(goal.pay)
                if reward_by_bonus.setdefault(bonus, reward) != reward:
                    conflicting_bonuses.add(bonus)
    for key, row in ranks.items():
        row["role_progression"] = level_requirement(row["required_role_level"], capacity)
        row["ground"] = inspect_contact_ground(row["contacts"], scenes)
        blocked = set(row["blocked"]) | {row["role_progression"]["reason"]}
        blocked.update(record["reason"] for record in row["ground"].values() if record["reason"])
        if not trial and not rank_graph:
            blocked.add("cultivation_progression_missing")
        if trial_rank is not None and cultivation_fact_met(
            row["binding"],
            rank_id=trial_rank["rank_id"],
            camp=trial_rank["camp"],
            level=trial_rank["milestone_level"],
        ):
            blocked.discard("cultivation_state_unavailable")
        if key in releases:
            reward = plan.payouts.get(goals[key].pay)
            if row["bonus_id"] in conflicting_bonuses:
                reward = None
            profile, blocked = compile_rank_report(key, row, trial_rank, releases[key], scenes, capacity, reward)
            if profile is not None:
                drafts = settings.get("quest") or []
                drafts = drafts if isinstance(drafts, list) else [drafts]
                parse_missions([*drafts, *compiled, profile])
                compiled.append(profile)
                row["reward_source"] = {
                    "kind": "author_balance",
                    "bonus_id": row["bonus_id"],
                    "payout": goals[key].pay,
                }
                row["runtime_ready"] = row["reward_ready"] = True
        row["blocked"] = sorted(blocked)
    levels = read_personal_level_sources(root, level_ids, catalog=catalog)
    for key, row in levels.items():
        if row["reason"] is not None:
            continue
        goal = goals[key]
        if (goal.stage, goal.level) != (row["stage"], row["level"]):
            row["reason"] = "goal_threshold_mismatch"
            continue
        admission = admissions.get(key, {"verified": False, "blocked": []})
        row["admission"] = admission
        minimum = admission.get("min_level")
        threshold = max(minimum, row["raw_level"]) if type(minimum) is int and minimum > 0 else None
        row["role_progression"] = level_requirement(threshold, capacity)
        pending = (level_batch or {}).get("pending", {}).get(str(key), {})
        row["queued_offer"] = bool((pending.get("offer") or {}).get("personal_level_report"))
        row["parent_configured"] = row["parent"] in missions
    summary = {
        "rank_missions": len(ranks),
        "rank_bindings_verified": sum(row["binding"]["status"] == "ready" for row in ranks.values()),
        "rank_author_routes": sum(row["author_mode"] is not None for row in ranks.values()),
        "rank_role_progression": dict(Counter(row["role_progression"]["reason"] for row in ranks.values())),
        "rank_blockers": dict(Counter(reason for row in ranks.values() for reason in row["blocked"])),
        "rank_runtime_ready": sum(row["runtime_ready"] for row in ranks.values()),
        "level_missions": len(levels),
        "level_sources_verified": sum(row["reason"] is None for row in levels.values()),
        "level_queued": sum(row.get("queued_offer", False) for row in levels.values()),
        "level_role_progression": dict(
            Counter(row["role_progression"]["reason"] for row in levels.values() if "role_progression" in row)
        ),
    }
    return {
        "summary": summary,
        "role_progression": capacity,
        "cultivation_state": cultivation,
        "rank_routes": ranks,
        "compiled_rank_missions": compiled,
        "level_routes": levels,
    }


def main(argv=None):
    """Print independent numeric progression evidence without opening a game database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Matching offline reference package")
    parser.add_argument(
        "--schema",
        type=Path,
        required=True,
        help="Matching numeric declarations, or - for stdin",
    )
    parser.add_argument(
        "--admission-checks",
        type=Path,
        required=True,
        help="Existing admission audit JSON",
    )
    parser.add_argument("--balance", type=Path, required=True, help="Authored objective and reward TOML")
    parser.add_argument("--policy", type=Path, required=True, help="Authored rank route policy TOML")
    parser.add_argument(
        "--profile",
        type=Path,
        required=True,
        action="append",
        help="Resolved game profile in load order",
    )
    parser.add_argument("--level-batch", type=Path, help="Optional personal level batch diagnostics")
    parser.add_argument(
        "--rank-profile-output",
        type=Path,
        help="Write ready rank missions as a JSON quest fragment",
    )
    args = parser.parse_args(argv)
    try:
        schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
        plan = BalancePlan.model_validate(read_profile_document(args.balance))
        policy = RankRoutePolicy.model_validate(read_profile_document(args.policy))
        with redirect_stdout(sys.stderr):
            _, options = parse_options(
                [],
                database=":memory:",
                api_port=0,
                game_port=0,
                allow_registration=False,
                require_game=True,
                scenario=resolve_scenario(ConfigFiles.load(args.profile)),
            )
            root = options.game_profession_cdn_root
            if root is None:
                raise ValueError("Missing mounted progression catalog")
            primary, settings = game_options(options)
            ids = {key for goal in plan.goals if goal.kind in ("cultivation_rank", "reach_level") for key in goal.ids}
            admissions = read_admissions(
                root,
                args.apk,
                schema,
                ids,
                read_mission_links(root),
                read_json_profile(args.admission_checks)["missions"],
            )
            report = progression_report(
                root,
                plan,
                primary,
                settings,
                policy,
                admissions,
                level_batch=read_json_profile(args.level_batch) if args.level_batch else None,
            )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.rank_profile_output:
        if not report["compiled_rank_missions"]:
            parser.error("No rank missions have all required release evidence")
        args.rank_profile_output.write_text(
            json.dumps(report["compiled_rank_missions"], indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
