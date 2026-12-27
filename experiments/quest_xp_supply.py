"""Validate complete level-one career receipts against the configured and mounted XP curves."""

import hashlib
import json
from dataclasses import asdict

from pydantic import BaseModel

from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, selected_successor, snapshot
from pwm.game.global_cultivation import CultivationRanks
from pwm.game.global_game import (
    MAX_EXPERIENCE,
    ManualLevelGate,
    grow_role,
    parse_cultivation,
    parse_starting_stats,
    progression_rules,
)
from pwm.game.global_missions import parse_missions


def level_costs(level_rows):
    """Return the cumulative raw threshold to reach each contiguous catalog level."""
    if not level_rows or set(level_rows) != set(range(1, max(level_rows) + 1)):
        raise ValueError("LevelUp must cover every level from one to the catalog ceiling")
    costs, total = {}, 0
    for level, row in sorted(level_rows.items()):
        needed = row.get("m_ExpNeed")
        if (
            type(row.get("m_Id")) is not int
            or row["m_Id"] != level
            or type(needed) is not int
            or not 1 <= needed <= MAX_EXPERIENCE
        ):
            raise ValueError(f"Invalid LevelUp threshold for {level}")
        costs[level] = total
        total += needed
    return costs


def xp_profile_id(primary, settings):
    """Identify the loaded mission, progression and route settings used for career evidence.

    Args:
        primary: Primary gameplay scene.
        settings: Resolved game options from the selected profile.
    Returns:
        Deterministic SHA-256 identity of the mission-related loaded options.
    """
    fields = ("quest", "progression", "level_gate", "starting_stats", "combat", "bag", "cultivation", "practice")
    data = {field: settings.get(field) for field in fields}
    if (cycle := settings.get("mission_trade")) is not None:
        data["mission_trade"] = cycle.model_dump(mode="json")
    data["models"] = sorted(settings.get("creation_models") or ())
    data["scenes"] = [
        {
            "class": scene.class_id,
            "spawn": scene.spawn,
            "start_professions": scene.start_professions,
            "ground": scene.ground_profile,
            "require_ground_contact": scene.require_ground_contact,
            "exit_to": scene.exit_to,
            "exit_position": scene.exit_position,
            "npcs": [asdict(npc) for npc in scene.npcs],
            "mission_portals": [asdict(portal) for portal in scene.mission_portals],
        }
        for scene in sorted((primary, *settings.get("extra_scenes", ())), key=lambda item: item.class_id)
    ]

    return profile_digest(data)


def profile_digest(data):
    """Fingerprint a resolved selection of gameplay settings.

    Args:
        data: Named inputs including typed settings and embedded server rules.

    Returns:
        Stable identity independent of the order of object fields.
    """

    def profile_value(value):
        """Preserve typed rule contents embedded in resolved server dataclasses.

        Args:
            value: A resolved rule that requires JSON conversion.

        Returns:
            Its ordinary fields, retaining the validated values.
        """
        return value.model_dump(mode="json") if isinstance(value, BaseModel) else asdict(value)

    encoded = json.dumps(
        data,
        default=profile_value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def reward_receipt(database, role_id, mission, before, after):
    """Capture the after-commit persisted progression and actual mission history.

    Args:
        database: Transaction containing the just-committed role mission state.
        role_id: Character receiving the confirmed reward.
        mission: Active mission profile whose reward was checked by the TCP scenario.
        before: Role snapshot immediately before collecting the reward.
        after: Role snapshot after the checked reward.
    Returns:
        JSON-compatible one-time receipt, including the actual branch choice if present.
    """
    return {
        "mission_id": mission.mission_id,
        "before": [before["level"], before["experience"]],
        "after": [after["level"], after["experience"]],
        "stages": {str(key): stage for key, stage, _ in snapshot(database, role_id)},
        "choice": selected_successor(database, role_id, mission.mission_id) if mission.choice else None,
    }


def read_xp_witnesses(paths):
    """Read explicit natural career receipts from independent acceptance logs.

    Args:
        paths: Log paths emitted by the clean starter-route acceptance scenario.
    Returns:
        Ordered witness records for independently tested characters.
    Raises:
        ValueError: A log is repeated or a witness record is malformed.
        OSError: An input log cannot be read.
    """
    witnesses, seen = [], set()
    for path in paths:
        with path.open("rb") as stream:
            identifier = hashlib.file_digest(stream, "sha256").hexdigest()
        if identifier in seen:
            raise ValueError("Duplicate XP acceptance log")
        seen.add(identifier)
        with path.open(encoding="utf-8") as source:
            for number, line in enumerate(source, 1):
                line = line.lstrip(". ")
                if not line.startswith("{") or "game_xp_supply_witness" not in line:
                    continue
                try:
                    row = json.loads(line)
                    if row.pop("event") == "game_xp_supply_witness":
                        witnesses.append(row)
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"{path.name}:{number}: malformed XP witness") from error
    return witnesses


def _position(value):
    """Parse a saved level and retained XP pair without implicit coercion."""
    if (
        not isinstance(value, list)
        or len(value) != 2
        or any(type(v) is not int for v in value)
        or value[0] < 1
        or not 0 <= value[1] <= MAX_EXPERIENCE
    ):
        raise ValueError("Malformed saved XP position")
    return tuple(value)


def _stages(value):
    """Decode the observed mission stages from one actual after-commit readback."""
    if not isinstance(value, dict) or any(
        not isinstance(key, str)
        or not key.isascii()
        or not key.isdecimal()
        or str(int(key)) != key
        or int(key) <= 0
        or type(stage) is not int
        or stage not in (ACCEPTED, COMPLETED, TURNED_IN)
        for key, stage in value.items()
    ):
        raise ValueError("Malformed observed mission stages")
    return {int(key): stage for key, stage in value.items()}


def mission_numeric_gate(mission):
    """Return the minimum level and intersected professions for one configured quest.

    An unrestricted role group is None. An empty set means conflicting
    restrictions, so no profession can satisfy the gate.
    """
    jobs = [mission.start_professions]
    minimum = mission.ready_for_ascension or mission.reach_level or 1
    if mission.access is not None:
        jobs.append(mission.access.professions)
        minimum = max(minimum, mission.access.min_level)
    if mission.transfer_profession is not None:
        jobs.append((mission.transfer_profession,))
    for profile in (mission.copy_scene, mission.client_accept):
        if profile is not None:
            minimum = max(minimum, profile.min_level)
            jobs.append(profile.allowed_professions)
    groups = [set(group) for group in jobs if group]
    return minimum, set.intersection(*groups) if groups else None


def _eligible(mission, role, stages, selections, cultivation):
    """Check stored mission admission and earned thresholds for this one receipt."""
    minimum, jobs = mission_numeric_gate(mission)
    owner = mission.choice_prerequisite
    predecessor_met = not mission.prerequisites or any(stages.get(key) == TURNED_IN for key in mission.prerequisites)
    if mission.merge_choices:
        selected = [k for k in mission.prerequisites if stages.get(k) == TURNED_IN]
        predecessor_met = len(selected) == 1 and selections.get(selected[0]) == mission.mission_id
    elif owner is not None:
        if mission.choice_alternative:
            predecessor_met = (
                selections[owner] == mission.mission_id
                if owner in selections
                else (owner not in stages and predecessor_met)
            )
        else:
            predecessor_met = predecessor_met and selections.get(owner) == mission.mission_id
    rank_met = True
    if mission.reach_cultivation is not None:
        if isinstance(cultivation, CultivationRanks):
            rank_met = cultivation.report_level_from_stages(stages, mission) == mission.reach_cultivation
        else:
            trial_id, target = cultivation
            rank_met = (
                target == mission.reach_cultivation
                and mission.cultivation_trial_id in (None, trial_id)
                and stages.get(trial_id) in (COMPLETED, TURNED_IN)
            )
    return (
        role["level"] >= minimum
        and (jobs is None or role["profession"] in jobs)
        and predecessor_met
        and (mission.trade_prerequisite is None or stages.get(mission.trade_prerequisite.mission_id) == TURNED_IN)
        and not any(key in stages for key in mission.excluded_missions)
        and (mission.access is None or not mission.access.reasons(role, stages))
        and rank_met
    )


def _verify_history(witness, model, initial, missions, rules, cap, cultivation, ascensions):
    """Replay one ordered role history from level one, crediting only actual mission receipts."""
    role = dict(initial, profession=model[0], level=1, experience=0)
    if not isinstance(witness.get("receipts"), list) or not witness["receipts"]:
        raise ValueError("XP witness has no natural career receipts")
    delivered, selections, previous = [], {}, {}
    mission_xp = 0
    for step in witness["receipts"]:
        if not isinstance(step, dict) or set(step) != {"mission_id", "before", "after", "stages", "choice"}:
            raise ValueError("Malformed XP receipt")
        key = step["mission_id"]
        if type(key) is not int or key not in missions or key in delivered:
            raise ValueError("Unknown or duplicate XP receipt")
        if _position(step["before"]) != (role["level"], role["experience"]):
            raise ValueError("XP receipt history is not contiguous from level one")
        mission = missions[key]
        observed = _stages(step["stages"])
        if set(observed) - missions.keys() or {k for k, stage in observed.items() if stage == TURNED_IN} != set(
            delivered
        ) | {key}:
            raise ValueError("Observed turn-ins disagree with the complete receipt sequence")
        choice = step["choice"]
        if mission.choice:
            if (
                type(choice) is not int
                or choice not in mission.choice
                or observed.get(choice) not in (ACCEPTED, COMPLETED)
            ):
                raise ValueError("Observed choice does not prove a single accepted successor")
        elif choice is not None:
            raise ValueError("Unexpected observed choice")
        newly_accepted = {mission.auto_accept_next, choice} - previous.keys()
        prior = {k: stage for k, stage in observed.items() if k != key and k not in newly_accepted}
        branches = mission.choice or ()
        already_started = any(missions[branch].choice_alternative for branch in branches) and any(
            branch in prior for branch in branches
        )
        if already_started or not _eligible(mission, role, prior, selections, cultivation):
            raise ValueError(f"Mission {key} was not admitted by the earned history")
        if (boundary := mission.ready_for_ascension) is not None and (
            boundary not in ascensions
            or role["level"] != boundary
            or role["experience"] < rules[boundary][0]
            or prior.get(ascensions[boundary]) == TURNED_IN
        ):
            raise ValueError(f"Mission {key} has no funded, pending ascension")
        if choice is not None:
            selections[key] = choice
        role["experience"] += mission.experience
        if role["experience"] > MAX_EXPERIENCE:
            raise ValueError("XP receipt exceeds the saved experience limit")
        while role["level"] < cap and role["level"] not in ascensions and (rule := rules.get(role["level"])):
            advanced = grow_role(role, rule)
            if advanced is None:
                break
            role = advanced
        if _position(step["after"]) != (role["level"], role["experience"]):
            raise ValueError(f"Mission {key} XP receipt disagrees with the verified curve")
        delivered.append(key)
        mission_xp += mission.experience
        previous = observed
    if _position(witness["final"]) != (role["level"], role["experience"]):
        raise ValueError("Final saved XP does not match the natural quest receipts")
    return {"level": role["level"], "experience": role["experience"], "mission_xp": mission_xp, "missions": delivered}


def verify_xp_supply(primary, settings, level_rows, witnesses):
    """Validate lower XP bounds demonstrated by actual uninterrupted career histories.

    A witness is tied to the loaded profile, complete one-time turn-in sequence
    and observed saved states. Independent characters or conflicting choice
    branches never share their awards. Manual level changes or XP from outside
    the captured natural career invalidate the affected history.

    Args:
        primary: Primary configured gameplay scene.
        settings: Resolved game settings used by the acceptance scenario.
        level_rows: Contiguous mounted LevelUp rows indexed by current level.
        witnesses: Explicit natural career witness records from acceptance logs.
    Returns:
        Best independent proof per observed creation model and missing models.
    Raises:
        ValueError: A curve, profile identity, progression or receipt is inconsistent.
    """
    costs = level_costs(level_rows)
    identity = xp_profile_id(primary, settings)
    missions = parse_missions(settings.get("quest") or None)
    cultivation = parse_cultivation(settings.get("cultivation"), missions)
    automatic, manual = progression_rules(settings.get("progression"))
    gate = ManualLevelGate.parse(settings.get("level_gate"), manual, missions)
    cap = gate.max_auto_level if gate else automatic.max_auto_level if automatic else 1
    if max(costs) < cap:
        raise ValueError("Mounted LevelUp curve is incomplete through the configured automatic level cap")
    initial = parse_starting_stats(settings.get("starting_stats"))
    models = settings.get("creation_models") or initial.keys()
    expected = {f"{job}:{sex}": (job, sex) for job, sex in models}
    best = {}
    for witness in witnesses:
        if (
            not isinstance(witness, dict)
            or set(witness) != {"profile_id", "model", "receipts", "final"}
            or witness["profile_id"] != identity
        ):
            raise ValueError("XP witness profile does not match the loaded mission and progression profile")
        name = witness["model"]
        model = expected.get(name)
        if model not in initial:
            raise ValueError("XP witness model has no matching starting stats")
        rules = automatic.rules.get(model[0], {}) if automatic else {}
        if any(level not in costs or level_rows[level]["m_ExpNeed"] != rule[0] for level, rule in rules.items()):
            raise ValueError("Configured automatic progression differs from mounted LevelUp costs")
        outcome = _verify_history(
            witness, model, initial[model], missions, rules, cap, cultivation, automatic.ascension_gates if automatic else {},
        )
        budget_level = max(level for level, cost in costs.items() if cost <= outcome["mission_xp"])
        outcome["catalog_budget_level"] = budget_level
        outcome["catalog_budget_remainder"] = outcome["mission_xp"] - costs[budget_level]
        current = best.get(name)
        count = current["witnesses"] + 1 if current else 1
        if current is None or (outcome["level"], outcome["mission_xp"]) > (current["level"], current["mission_xp"]):
            best[name] = outcome
        best[name]["witnesses"] = count
    professions = {}
    for job in sorted({model[0] for model in expected.values()}):
        names = {name for name, model in expected.items() if model[0] == job}
        observed = sorted(names & best.keys())
        professions[str(job)] = {
            "observed_models": observed,
            "missing_models": sorted(names - best.keys()),
            "highest_witnessed_level": max((best[name]["level"] for name in observed), default=None),
            "highest_catalog_budget_level": max(
                (best[name]["catalog_budget_level"] for name in observed), default=None
            ),
            "level_proved_for_all_models": min(best[name]["level"] for name in observed)
            if names <= best.keys()
            else None,
        }
    return {
        "profile_id": identity,
        "models": best,
        "professions": professions,
        "missing_models": sorted(expected.keys() - best.keys()),
    }
