"""Compile mechanics in batches and admit only grounded, reachable NPC chains."""

import argparse
import json
import sys
from collections import Counter, deque
from contextlib import redirect_stdout
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from audit_quest_balance import report_missions, summarize_graph
from compile_authored_mission_rules import export_toml
from compile_quest_balance import BalancePlan, Offer, compile_balance, offer_action

from pwm.config.base import Model, read_json_profile, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_rules import SERVER_ACTION_TYPES, ReachAction, Rule, load_continuations, reports_at_target
from pwm.config.quests import DistinctMissionIds, PaySilver, ReachLevel, Speak, Wait
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import parse_missions

ACTIONS = {"speak": Speak, "reach": ReachAction, "wait": Wait, "pay_silver": PaySilver, "reach_level": ReachLevel}


class Admissions(Model):
    """Allow local standalone entry only for reviewed side-story roots."""

    independent: DistinctMissionIds


def infer_offer(goal, pair, row, *, independent):
    """Bind one manual goal without guessing a script, trigger or missing contact.

    Args:
        goal: Priced author objective.
        pair: Mounted mission and logic types.
        row: Validated numeric action and contact fields.
        independent: Whether there are no incoming catalog links.

    Returns:
        Settings for the ordinary offer compiler, subject to graph and route checks.

    Raises:
        ValueError: A required condition cannot be expressed safely.
    """
    if goal.kind not in ACTIONS:
        raise ValueError("other_mechanic")
    if row["AutoAccept"] != "0" or row["AutoComit"] != "0" or row["AutoAcceptTrigerType"] not in ("0", "1"):
        raise ValueError("trigger")
    if any(int(row[field]) > 0 for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2")):
        raise ValueError("script_or_secondary_action")
    if any(int(row[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")):
        raise ValueError("flight")
    if independent and pair[0] != 4:
        raise ValueError("special_entry")
    giver = int(row["AceptNpcDataID"])
    delivery = int(row["ComitNpcDataID"])
    if goal.kind == "reach" and pair == (4, 5) and reports_at_target(row):
        offer = Offer(
            open_at_npc=independent, report_at_area=True, reach_point="target", correct_contact_height="giver"
        )
    else:
        if delivery <= 0 or int(row["ComitNpcSceneID"]) <= 0:
            raise ValueError("missing_delivery")
        if giver <= 0 and not (independent and goal.kind == "speak" and pair == (4, 3)):
            raise ValueError("missing_giver")
        if giver > 0 and row["AceptNpcSceneID"] != row["ComitNpcSceneID"]:
            raise ValueError("transfer")
        if giver == delivery and any(float(row[f"AceptPos{axis}"]) != float(row[f"ComitPos{axis}"]) for axis in "XZ"):
            raise ValueError("moving_contact")
        point = None
        if goal.kind == "reach":
            point = "delivery" if all(float(row[f"TarPos{axis}0"]) == -1 for axis in "XYZ") else "target"
        offer = Offer(
            open_at_npc=independent and giver > 0,
            open_at_delivery=independent and giver <= 0,
            dialogue=goal.kind == "speak",
            reach_point=point,
            correct_contact_height="both" if giver > 0 else "delivery",
        )
    offer_action(goal, offer)
    if pair not in SERVER_ACTION_TYPES[ACTIONS[goal.kind]]:
        raise ValueError("type_pair")
    return offer


def select_chains(catalog, roots, candidates, check, *, existing=()):
    """Walk verified linear prefixes, leaving unverified descendants disabled.

    Args:
        catalog: Complete catalog, including client and conditional branches.
        roots: Independently reviewed entry points.
        candidates: Mission IDs with derived actions.
        check: Bind and walk a candidate, raising ValueError on a rejected route.
        existing: Prior hand-ins already available in the mounted world.

    Returns:
        Admitted IDs in route order and a reason for every other candidate.
    """
    incoming = predecessor_links(catalog, candidates)
    queue = deque()
    children, held = {}, {}
    for key in sorted(candidates):
        parents = incoming[key]
        if not parents:
            if key in roots:
                queue.append((key, None))
            else:
                held[key] = "unapproved_entry"
            continue
        parent = next(iter(parents))
        client, links, _ = catalog[parent]
        if len(parents) != 1 or client or links != {"NextMisID0": key}:
            held[key] = "conditional_link"
            continue
        if parent in existing:
            queue.append((key, parent))
        else:
            children[parent] = key
            held[key] = "pending_parent"
    admitted = []
    while queue:
        key, parent = queue.popleft()
        try:
            check(key, parent)
        except ValueError as error:
            held[key] = str(error)
            continue
        held.pop(key, None)
        admitted.append(key)
        if key in children:
            queue.append((children[key], key))
    return admitted, held


def walk(scene, mission, start, kind):
    """Plan a walk through the actual acceptance, objective and turn-in areas.

    Args:
        scene: Loaded map including any candidate contact.
        mission: Runtime mission with bound areas.
        start: End of the preceding route or the independent giver.
        kind: Objective to visit between acceptance and hand-in.

    Returns:
        Last reachable point on this route.

    Raises:
        ValueError: No checked walking route was found within the search budget.
    """
    visits = [(mission.npc.area, False)]
    if kind in ("reach", "speak"):
        visits.append((mission.action, kind == "reach"))
    visits.append((mission.turn_in_npc.area, False))
    for area, require_step in visits:
        try:
            path = route_to(scene, start, area, require_step=require_step)
        except AssertionError as error:
            raise ValueError("no_ground_route") from error
        if path:
            start = path[-1]
    return start


def bind_chains(root, catalog, admissions, goals, candidates, draft, scenes, quests):
    """Dry-run the server loader and keep only checked, connected route prefixes.

    Args:
        root: Mounted numeric tables.
        catalog: Complete mission links.
        admissions: Standalone permissions for this playtest.
        goals: Objective by ID.
        candidates: Inferred offers awaiting graph and movement checks.
        draft: Compiled candidate rules and rewards.
        scenes: Local scene index, extended only for successful actions.
        quests: Initial ordered runtime mission definitions.

    Returns:
        Selected IDs and the rejected dependency or route for each other candidate.
    """
    rules = {row["mission_id"]: Rule.model_validate(row) for row in draft["rules"]}
    endpoints = {
        key: mission.turn_in_npc.area.position
        for key, mission in parse_missions(quests).items()
        if mission.turn_in_npc
        and mission.turn_in_npc.data_id
        and not mission.move_recipient
        and not mission.auto_accept_next
        and not mission.enter_scene_on_turn_in
    }
    silver = {}

    def check(key, parent):
        """Keep a route extension only if the real loader and planner agree.

        Args:
            key: Candidate mission ID.
            parent: Optional preceding ID.
        """
        trial = scenes.copy()
        added = load_continuations(root, {key: rules[key]}, draft["fixed_rewards"], quests, trial)
        mission = parse_missions(quests + added)[key]
        available = silver.get(parent, 0)
        if mission.pay_silver and available < mission.pay_silver:
            raise ValueError("unverified_funds")
        if mission.reach_level and mission.reach_level > 1:
            raise ValueError("unverified_progression")
        start = mission.npc.area.position if parent is None else endpoints[parent]
        endpoints[key] = walk(trial[mission.scene_class], mission, start, goals[key].kind)
        silver[key] = available + mission.silver - (mission.pay_silver or 0)
        quests.extend(added)
        scenes.update(trial)

    return select_chains(catalog, admissions.independent, candidates, check, existing=endpoints)


def blocked_routes(pending):
    """Count each pending ID at its nearest structural entry, without asserting playability.

    Args:
        pending: Audited mission rows with upstream paths including client steps.

    Returns:
        Counts by primary blocking entry and IDs without a known upstream path.
    """
    groups = Counter()
    unresolved = []
    for row in pending:
        if path := row["frontier_path"]:
            groups[path[-1]] += 1
        else:
            unresolved.append(row["mission_id"])
    return {"groups": dict(groups.most_common()), "unresolved": unresolved}


def assemble(baseline, document, admissions, profiles):
    """Infer static rules, then release the subset reached on the actual terrain.

    Args:
        baseline: Original complete missing-mission inspection with numeric references.
        document: Balance plan including the explicitly reviewed starting profile.
        admissions: Local policy for independent introductions.
        profiles: Complete profile list with the explicit offers already loaded.

    Returns:
        Combined plan and a diagnostic keyed by every unassigned mission ID.

    Raises:
        ValueError: Profile inputs, approvals or authored data disagree.
    """
    files = ConfigFiles.load(profiles)
    _, options = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    root = options.game_profession_cdn_root
    if root is None:
        raise ValueError("Missing world catalog root")
    primary, settings = game_options(options)
    scenes = {scene.class_id: scene for scene in [primary, *settings["extra_scenes"]]}
    quests = settings["quest"]
    catalog = read_mission_links(root)
    initial, _ = report_missions(root, catalog, baseline, check_modes=False)
    plan = BalancePlan.model_validate(document)
    compile_balance(baseline, document)
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    configured = set(parse_missions(quests))
    server = {key for key, (client, _, _) in catalog.items() if not client}
    if server & configured != (server - initial.keys()) | set(map(int, plan.offers)):
        raise ValueError("World must contain exactly the existing offers from the balance plan")
    pending = initial.keys() - configured
    if any(key not in pending or initial[key]["predecessors"] for key in admissions.independent):
        raise ValueError("Standalone approvals require unlinked, pending catalog entries")
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", pending, ("AutoAcceptTrigerType",)) if pending else {}
    contacts = read_mission_contacts(root, pending) if pending else {}
    candidates, reasons = {}, {}
    for key in sorted(pending):
        try:
            offer = infer_offer(
                goals[key],
                catalog[key][2],
                rows[key] | triggers[key] | contacts[key],
                independent=not initial[key]["predecessors"],
            )
        except ValueError as error:
            reasons[key] = str(error)
        else:
            candidates[key] = offer.model_dump(exclude_defaults=True)
    proposed = document | {"offers": document["offers"] | {str(k): v for k, v in candidates.items()}}
    draft = compile_balance(baseline, proposed)
    admitted, held = bind_chains(root, catalog, admissions, goals, candidates, draft, scenes, quests.copy())
    reasons.update(held)
    released = {str(key): candidates[key] for key in admitted}
    combined = document | {"offers": document["offers"] | released}
    graph = summarize_graph(catalog, set(reasons), configured | set(admitted))
    routes = blocked_routes({"mission_id": key, **row} for key, row in graph.items())
    return combined, {
        "frontier": routes,
        "previous": len(plan.offers),
        "matched": len(candidates),
        "added": admitted,
        "remaining": len(reasons),
        "reasons": dict(Counter(reasons.values()).most_common()),
        "pending": {
            key: {"goal": goals[key].kind, "reason": reasons[key], "offer": candidates.get(key)}
            for key in sorted(reasons)
        },
    }


def main():
    """Export a new profile overlay and separate diagnostics, without opening a database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Complete original report with numeric references")
    parser.add_argument("--balance", type=Path, required=True, help="Original commented quest balance TOML")
    parser.add_argument("--policy", type=Path, required=True, help="Standalone NPC approval TOML")
    parser.add_argument("--profile", type=Path, required=True, action="append", help="Existing world input, in order")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for rules and audit inputs")
    args = parser.parse_args()
    try:
        baseline = read_json_profile(args.baseline)
        source = args.balance.read_text(encoding="utf-8-sig")
        document = tomlkit.parse(source)
        policy = Admissions.model_validate(read_profile_document(args.policy))
        with redirect_stdout(sys.stderr):
            combined, result = assemble(baseline, document.unwrap(), policy, args.profile)
        draft = compile_balance(baseline, combined)
        for key in result["added"]:
            document["offers"][str(key)] = combined["offers"][str(key)]
        export_toml(args.output_dir, draft)
        (args.output_dir / "balance.toml").write_text(document.as_string(), encoding="utf-8")
        (args.output_dir / "batch.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({key: value for key, value in result.items() if key not in {"pending", "frontier"}}))


if __name__ == "__main__":
    main()
