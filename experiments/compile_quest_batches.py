"""Compile mechanics in batches and admit only grounded, reachable NPC chains."""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from audit_quest_balance import report_missions, summarize_graph
from compile_authored_mission_rules import export_toml
from compile_quest_balance import BalancePlan, Offer, compile_balance, offer_action
from quest_batch_routes import Admissions, forecast_dependencies, resolve_routes, select_chains
from quest_dialogue_contacts import _read_partitioned
from quest_encounters import encounter_fields, report_encounter
from quest_level_goals import materialize_levels

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_destinations import locate_mission_destinations
from pwm.config.mission_dialogues import (
    REPORT_ONLY_DIALOGUE_TYPES,
    REVIEWED_DIALOGUE_TYPES,
    dialogue_event_npcs,
    report_only_dialogue_npc,
    review_report_only_dialogues,
    reviewed_dialogue_npcs,
)
from pwm.config.mission_escorts import escort_routes, load_escort_prerequisites
from pwm.config.mission_letters import read_letter_sources
from pwm.config.mission_levels import personal_level_shape, read_personal_level_sources
from pwm.config.mission_rules import (
    CATALOG_TURN_IN_DIALOGUE_TYPES,
    SERVER_ACTION_TYPES,
    LootAction,
    MissionTables,
    ReachAction,
    Rule,
    inspection_at_target,
    load_continuations,
    private_walk_shape,
    public_walk_shape,
    report_search,
    reports_at_target,
    story_entry_npc,
    survey_destination,
    travels_with_reporter,
)
from pwm.config.mission_walk_reports import public_report_walk_npcs, verify_public_walk_reports
from pwm.config.open_defeats import defeat_catalog, plan_open_defeats
from pwm.config.quests import Arrival, ChooseBranch, Copy, PaySilver, ReachLevel, RefineGear, Speak, Wait
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_game import AutomaticProgression
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MissionArea,
    parse_missions,
    validate_area_scene,
    validate_arrival_scene,
    validate_arrival_walk,
    validate_pickup_scene,
)

ACTIONS = {
    "survey": Arrival,
    "speak": Speak,
    "choose_branch": ChooseBranch,
    "inspect": Speak,
    "clear_instance": Copy,
    "training_defeat": Copy,
    "defeat": LootAction,
    "collect_defeat_drops": LootAction,
    "refine_gear": RefineGear,
    "reach": ReachAction,
    "wait": Wait,
    "pay_silver": PaySilver,
    "reach_level": ReachLevel,
}


SKIP_ACTION_PREFIXES = (
    "dialogue_",
    "choice_",
    "catalog_turn_in_",
    "reviewed_dialogue_",
    "report_only_dialogue_",
    "personal_level_",
    "story_entry_",
)


def workshop_offer(key, goal, route, row, missions, workshop):
    """Match the first rank to the equipment and stone on the preceding report.

    Args:
        key: Server objective after a client lesson.
        goal: Authored upgrade objective.
        route: Unique preceding mission and client step.
        row: Mounted conditions for the current mission.
        missions: Already assembled server missions.
        workshop: Loaded refinement rule from the bag profile.

    Returns:
        Offer fields bound to the exact event, script and supported equipment.

    Raises:
        ValueError: The chain cannot provide the requested upgrade.
    """
    error = "unverified_workshop"
    if (
        workshop is None
        or not workshop.npc_data_id
        or route.blocked
        or len(route.parents) != 1
        or (goal.level or 1) != 1
    ):
        raise ValueError(error)
    if route.source == "client_steps" and len(route.fields.get("client_steps", ())) == 1:
        if int(row["EventTriggerID"]) != key or int(row["ScriptID"]) <= 0:
            raise ValueError(error)
        contacts = route.fields | {"script_id": int(row["ScriptID"]), "event_id": key}
    elif (
        route.source == "direct"
        and not route.fields
        and int(row["EventTriggerID"]) <= 0
        and int(row["ScriptID"]) <= 0
        and int(row["AceptNpcDataID"]) == int(row["ComitNpcDataID"]) > 0
    ):
        contacts = {}
    else:
        raise ValueError(error)
    grant = missions.get(route.parents[0])
    if not grant or not grant.profession_items or grant.items != ((workshop.material_id, workshop.material_quantity),):
        raise ValueError(error)
    items = sorted(set(grant.profession_items.values()))
    if not set(items) <= set(workshop.eligible_item_ids):
        raise ValueError(error)
    return contacts | {"refine_gear": {"level": 1, "item_ids": items}}


def infer_offer(goal, pair, row, *, independent, conditions=None):
    """Bind one supported goal without guessing a script, trigger or missing contact.

    Args:
        goal: Priced author objective.
        pair: Mounted mission and logic types.
        row: Validated numeric action and contact fields.
        independent: Whether this is a standalone entry.
        conditions: Resolved dependencies and missing local admission data.

    Returns:
        Settings for the ordinary offer compiler, subject to graph and route checks.

    Raises:
        ValueError: A required condition cannot be expressed safely.
    """
    conditions = conditions or {}
    if conditions.get("personal_level_report"):
        if (
            goal.kind != "reach_level"
            or independent
            or set(conditions) != {"personal_level_report", "automatic_from"}
            or not personal_level_shape(pair, row)
        ):
            raise ValueError("unverified_personal_level_report")
        offer = Offer(**conditions)
        offer_action(goal, offer)
        return offer
    if conditions.get("escort"):
        if (
            independent
            or pair != (2, 5)
            or conditions.keys() != {"escort"}
            or row["AutoAccept"] != "1"
            or row["AutoAcceptTrigerType"] != "1"
            or row["AutoComit"] != "0"
            or any(int(row[f]) > 0 for f in ("LogicID1", "LogicID2"))
            or any(int(row[f]) <= 0 for f in ("ScriptID", "EventTriggerID"))
        ):
            raise ValueError("unverified_escort")
        offer = Offer(escort=True, script_id=int(row["ScriptID"]), event_id=int(row["EventTriggerID"]))
        offer_action(goal, offer)
        return offer
    if goal.kind == "read_message":
        if (
            independent
            or pair[1] != 3
            or row["AutoAccept"] != "1"
            or row["AutoAcceptTrigerType"] != "11"
            or row["AutoComit"] != "0"
            or conditions.get("turn_in_trigger") != 11
            or any(int(row[f]) > 0 for f in ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID"))
        ):
            raise ValueError("unverified_letter")
        offer = Offer(**conditions)
        offer_action(goal, offer)
        return offer
    if conditions.get("portal_entry"):
        if (
            independent
            or pair != (3, 7)
            or row["AutoAccept"] != "0"
            or row["AutoAcceptTrigerType"] not in ("0", "1")
            or row["AutoComit"] != "1"
            or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID"))
            or not conditions.get("arrival_scene")
        ):
            raise ValueError("unverified_portal")
        offer = Offer(**conditions)
        offer_action(goal, offer)
        return offer
    if conditions.get("story_entry"):
        if not independent or goal.kind != "speak" or not story_entry_npc(pair, row):
            raise ValueError("story_entry_condition")
        offer = Offer(open_at_delivery=True, dialogue=True, correct_contact_height="delivery", **conditions)
        offer_action(goal, offer)
        return offer
    if conditions.get("copy_scene") and goal.kind in ("speak", "combat_encounter"):
        if independent or pair != ((2, 3) if goal.kind == "speak" else (2, 7)):
            raise ValueError("unapproved_encounter")
        offer = Offer(**conditions)
        offer_action(goal, offer)
        return offer
    if goal.kind not in ACTIONS:
        raise ValueError("other_mechanic")
    if conditions.get("grounded_if_unspecified"):
        if (
            goal.kind != "reach"
            or independent
            or conditions.keys() - {"letter_portal_id", "temporary_report"}
            != {"grounded_if_unspecified", "automatic_from"}
            or not public_report_walk_npcs(pair, row, grounded_if_unspecified=True)
        ):
            raise ValueError("unverified_grounded_walk")
        offer = Offer(reach_point="target", **conditions)
        if len(offer.automatic_from or ()) != 1 or offer.automatic_from[0].column != "NextMisID0":
            raise ValueError("unverified_grounded_walk")
        offer_action(goal, offer)
        return offer
    if conditions.get("accept_in_arrival"):
        if independent or pair != (2, 5) or not private_walk_shape(row):
            raise ValueError("unverified_private_walk")
        script, event = int(row["ScriptID"]), int(row["EventTriggerID"])
        offer = Offer(
            turn_in_on_move=True,
            reach_point="target",
            **conditions,
            **({"script_id": script} if script > 0 else {}),
            **({"event_id": event} if event > 0 else {}),
        )
        offer_action(goal, offer)
        return offer
    if goal.kind == "survey":
        if pair == (2, 5):
            if independent or conditions.keys() != {"automatic_from"} or not private_walk_shape(row, automatic=True):
                raise ValueError("unverified_private_survey")
            offer = Offer(turn_in_on_move=True, reach_point="target", **conditions)
            offer_action(goal, offer)
            return offer
        if independent or pair != (2, 7) or not conditions.get("pickup_counts"):
            raise ValueError("unverified_survey")
        destination = survey_destination(row)
        event = int(row["EventTriggerID"])
        if not destination or (event > 0 and event not in goal.ids):
            raise ValueError("survey_destination")
        offer = Offer(arrival_scene=destination, **conditions, **({"event_id": event} if event > 0 else {}))
        offer_action(goal, offer)
        return offer
    open_defeat = goal.kind in ("defeat", "collect_defeat_drops")
    combat_event = (
        (goal.kind, pair) in (("collect_defeat_drops", (2, 6)), ("defeat", (2, 2)))
        and conditions.get("open_defeat_type") == list(pair)
        and conditions.get("event_id") in goal.ids
        and conditions.get("event_id") == int(row["EventTriggerID"])
    )
    if open_defeat and (independent or not conditions.get("open_defeat_type")):
        raise ValueError("unapproved_open_defeat" if independent else "other_mechanic")
    trigger = conditions.get("turn_in_trigger")
    training = goal.kind == "training_defeat"
    automatic = bool(conditions.get("automatic_from") or conditions.get("choice_prerequisite") or trigger or training)
    interaction = bool(conditions.get("turn_in_on_interaction"))
    public_walk = (
        goal.kind == "reach" and not independent and not automatic and not interaction and public_walk_shape(pair, row)
    )
    choosing = goal.kind == "choose_branch"
    if choosing and (not conditions.get("choose_branch") or independent or automatic or interaction):
        raise ValueError("unapproved_choice")
    triggers = (str(trigger or 1),) if automatic else ("0", "1")
    if (
        row["AutoAccept"] != str(int(automatic))
        or row["AutoComit"] != str(int(interaction or choosing or public_walk))
        or row["AutoAcceptTrigerType"] not in triggers
    ):
        raise ValueError("trigger")
    transfer = bool(
        conditions.get("branch")
        and conditions.get("script_id")
        and goal.kind == "speak"
        and pair == (2, 3)
        and not automatic
        and not independent
        and not interaction
        and row["AceptNpcSceneID"] != row["ComitNpcSceneID"]
        and row["ScriptID"] == str(conditions["script_id"])
    )
    if training and (not conditions.get("script_id") or int(row["ScriptID"]) != conditions["script_id"]):
        raise ValueError("training_condition")
    workshop = goal.kind == "refine_gear"
    event_id = conditions.get("event_id")
    dialogue_event = (
        conditions.get("dialogue_event") is True
        and event_id is not None
        and event_id in goal.ids
        and goal.kind == "speak"
        and not independent
        and not automatic
        and not interaction
        and dialogue_event_npcs(event_id, (False, {}, pair), row) is not None
    )
    if conditions.get("dialogue_event") and not dialogue_event:
        raise ValueError("dialogue_condition")
    report_only_dialogue = conditions.get("report_only_dialogue") is True
    if report_only_dialogue and (
        goal.kind != "speak" or independent or report_only_dialogue_npc((False, {}, pair), row) is None
    ):
        raise ValueError("report_only_dialogue_condition")
    reviewed_dialogue = conditions.get("reviewed_dialogue") is True
    if reviewed_dialogue and (
        goal.kind != "speak"
        or independent
        or automatic
        or interaction
        or reviewed_dialogue_npcs((False, {}, pair), row) is None
    ):
        raise ValueError("reviewed_dialogue_condition")
    if (
        (int(row["ScriptID"]) > 0 and not (transfer or training or workshop))
        or (int(row["EventTriggerID"]) > 0 and not (dialogue_event or workshop or combat_event))
        or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2"))
    ):
        raise ValueError("script_or_secondary_action")
    movement = {int(row[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")}
    if movement - {-1, 0, 1}:
        raise ValueError("movement_invalid")
    if 1 in movement:
        raise ValueError("flight")
    if -1 in movement:
        raise ValueError("movement_unspecified")
    if independent and pair[0] != 4:
        raise ValueError("special_entry")
    giver = int(row["AceptNpcDataID"])
    delivery = int(row["ComitNpcDataID"])
    if goal.kind == "inspect" and (not automatic or pair != (4, 3) or not inspection_at_target(row)):
        raise ValueError("unverified_inspection")
    shared_transfer = conditions.get("public_transfer", False)
    if shared_transfer and (independent or goal.kind != "speak" or not travels_with_reporter(pair, row)):
        raise ValueError("unverified_public_transfer")
    if "branch" in conditions and goal.kind != "clear_instance" and not (transfer or training):
        raise ValueError("profession_requires_copy")
    if conditions.get("accept_at_report"):
        if independent or automatic or goal.kind != "reach" or not report_search(pair, row):
            raise ValueError("report_handoff")
        offer = Offer(reach_point="delivery", correct_contact_height="delivery", **conditions)
    elif choosing:
        offer = Offer(correct_contact_height="both", **conditions)
    elif interaction:
        if pair != (2, 3) or independent or automatic or giver <= 0 or delivery > 0:
            raise ValueError("unverified_area_interaction")
        offer = Offer(reach_point="delivery", correct_contact_height="giver", **conditions)
    elif public_walk:
        offer = Offer(
            turn_in_on_public_move=True,
            reach_point="target",
            correct_contact_height="giver",
            **conditions,
        )
    elif workshop:
        if independent or automatic or not conditions.get("refine_gear"):
            raise ValueError("unverified_workshop")
        offer = Offer(correct_contact_height="both", **conditions)
    elif goal.kind == "clear_instance" or training:
        if not conditions.get("copy_scene") or independent:
            raise ValueError("missing_copy")
        offer = Offer(**conditions)
    elif goal.kind == "reach" and pair == (4, 5) and reports_at_target(row):
        offer = Offer(
            open_at_npc=independent,
            report_at_area=True,
            reach_point="target",
            correct_contact_height="giver",
            **conditions,
        )
    else:
        if delivery <= 0 or int(row["ComitNpcSceneID"]) <= 0:
            raise ValueError("missing_delivery")
        if giver <= 0 and not automatic and not (independent and goal.kind == "speak" and pair == (4, 3)):
            raise ValueError("missing_giver")
        if giver > 0 and row["AceptNpcSceneID"] != row["ComitNpcSceneID"] and not (transfer or shared_transfer):
            raise ValueError("transfer")
        moving = (
            not shared_transfer
            and giver == delivery
            and any(float(row[f"AceptPos{axis}"]) != float(row[f"ComitPos{axis}"]) for axis in "XZ")
        )
        if conditions.get("move_recipient"):
            if not moving or independent or automatic or pair != (4, 5) or goal.kind != "reach":
                raise ValueError("invalid_moving_contact")
        elif moving:
            raise ValueError("moving_contact")
        point = None
        if goal.kind == "reach":
            point = "delivery" if all(float(row[f"TarPos{axis}0"]) == -1 for axis in "XYZ") else "target"
        offer = Offer(
            open_at_npc=independent and giver > 0,
            open_at_delivery=independent and giver <= 0,
            dialogue=goal.kind in ("speak", "inspect"),
            reach_point=point,
            correct_contact_height="both" if giver > 0 and not automatic else "delivery",
            **conditions,
        )
    offer_action(goal, offer)
    supported = ((2, 13),) if training else SERVER_ACTION_TYPES[ACTIONS[goal.kind]]
    if goal.kind == "reach" and not independent and public_report_walk_npcs(pair, row):
        supported = (*supported, pair)
    if open_defeat:
        supported = (tuple(offer.open_defeat_type),)
    if reviewed_dialogue:
        supported = REVIEWED_DIALOGUE_TYPES
    if report_only_dialogue:
        supported = REPORT_ONLY_DIALOGUE_TYPES
    if goal.kind == "speak" and trigger == 3 and conditions.get("automatic_from"):
        supported = CATALOG_TURN_IN_DIALOGUE_TYPES
    if pair not in supported:
        raise ValueError("type_pair")
    return offer


def walk(scene, mission, start, kind, *, source=None, defeat_targets=()):
    """Plan a walk through the actual acceptance, objective and turn-in areas.

    Args:
        scene: Loaded map including any candidate contact.
        mission: Runtime mission with bound areas.
        start: End of the preceding route or the independent giver.
        kind: Objective to visit between acceptance and hand-in.
        source: Private departure scene for a profession-specific exit.
        defeat_targets: Confirmed personal opponents to reach before reporting.

    Returns:
        Last reachable point on this route.

    Raises:
        ValueError: No checked walking route was found within the search budget.
    """
    visits = []
    if pickup := mission.pickup_prerequisite:
        validate_pickup_scene(mission, {mission.scene_class: scene})
        visits.extend((obj.area, False) for target in pickup.targets for obj in target.objects[: target.count])
    pickup_count = len(visits)
    if action := getattr(mission, "area_prerequisite", None):
        validate_area_scene(mission, {mission.scene_class: scene})
        visits.extend((area, False) for area in action.areas)
    if source is not None:
        try:
            route_to(source, start, mission.npc.area)
        except AssertionError as error:
            raise ValueError("no_departure_route") from error
        start = scene.spawn
    elif mission.npc:
        visits.append((mission.npc.area, False))
    if mission.visit_before_speech:
        visits.append((mission.visit_before_speech, True))
    if mission.copy_scene and mission.copy_scene.entry_area:
        visits.append((mission.copy_scene.entry_area, False))
    if kind in ("reach", "speak", "inspect") and not mission.copy_scene:
        visits.append((mission.action, kind == "reach"))
    elif kind == "survey" and mission.turn_in_on_move:
        visits.append((mission.action, True))
    visits.extend((MissionArea(actor.position, 0.5), False) for actor in defeat_targets)
    if mission.turn_in_npc and not getattr(mission, "remote_arrival_report", False):
        visits.append((mission.turn_in_npc.area, False))
    for index, (area, require_step) in enumerate(visits):
        if mission.copy_scene and index == len(visits) - 1:
            if not mission.copy_scene.return_position:
                raise ValueError("missing_return")
            start = mission.copy_scene.return_position
        try:
            path = route_to(scene, start, area, require_step=require_step, pickup=index < pickup_count)
        except AssertionError as error:
            raise ValueError("no_ground_route") from error
        if path:
            start = path[-1]
    return start


def bind_chains(root, routes, goals, candidates, draft, scenes, quests, tables, *, maximum_level=None):
    """Dry-run the server loader and keep only checked, connected route prefixes.

    Args:
        root: Mounted numeric tables.
        routes: Verified dependency candidates and blocked routes.
        goals: Objective by ID.
        candidates: Inferred offers awaiting graph and movement checks.
        draft: Compiled candidate rules and rewards.
        scenes: Local scene index, extended only for successful actions.
        quests: Initial ordered runtime mission definitions.
        tables: Numeric snapshot shared by all candidate prefixes.

    Returns:
        Selected IDs and the rejected dependency or route for each other candidate.
    """
    rules = {row["mission_id"]: Rule.model_validate(row) for row in draft["rules"]}
    existing = parse_missions(quests)
    endpoints = {
        key: {mission.turn_in_npc.area.position}
        for key, mission in existing.items()
        if mission.turn_in_npc and not mission.enter_scene_on_turn_in
    }
    endpoints.update(
        {
            key: {mission.action.position}
            for key, mission in existing.items()
            if mission.turn_in_on_public_move or mission.turn_in_on_move
        }
    )
    for key, mission in existing.items():
        if mission.arrival_scene:
            validate_arrival_scene(mission, scenes)
            endpoints[key] = {tuple(scenes[mission.arrival_scene].spawn)}
    for key, mission in existing.items():
        if (mission.read_message or mission.personal_level_report) and len(mission.prerequisites) == 1:
            parent = mission.prerequisites[0]
            if parent in endpoints and existing[parent].scene_class == mission.scene_class:
                endpoints[key] = endpoints[parent].copy()
    silver = {}

    def check(key, parents):
        """Keep a route extension only if the real loader and planner agree.

        Args:
            key: Candidate mission ID.
            parents: All active predecessor IDs.
        """
        if key in endpoints:
            return
        group = [key]
        if isinstance(rules[key].action, ChooseBranch):
            successors = rules[key].action.choose_branch.successors
            if any(
                child not in candidates
                or routes[child].blocked
                or routes[child].parents != (key,)
                or rules[child].choice_prerequisite != key
                for child in successors
            ):
                raise ValueError("unverified_choice_pair")
            group.extend(successors)
        trial = scenes.copy()
        prior = [quest.copy() for quest in quests]
        added = load_continuations(
            root,
            {member: rules[member].model_copy(deep=True) for member in group},
            draft["fixed_rewards"],
            prior,
            trial,
            tables=tables,
        )
        parsed = parse_missions(prior + added)
        trial_endpoints, trial_silver = {}, {}
        for member in group:
            mission = parsed[member]
            preceding = parents if member == key else (key,)
            if rules[member].story_entry:
                preceding = ()
            available_endpoints = endpoints | trial_endpoints
            available_silver = silver | trial_silver
            if any(parent not in available_endpoints for parent in preceding):
                raise ValueError("unverified_handoff")
            available = min((available_silver.get(parent, 0) for parent in preceding), default=0)
            if mission.pay_silver and available < mission.pay_silver:
                raise ValueError("unverified_funds")
            if mission.reach_level and mission.reach_level > 1:
                raise ValueError("unverified_progression")
            if (
                rules[member].report_only_dialogue
                and not rules[member].automatic_from
                and mission.access is not None
                and mission.access.min_level > 1
            ):
                if maximum_level is not None and mission.access.min_level > maximum_level:
                    raise ValueError("unreachable_access_level")
                raise ValueError("unverified_progression")
            if (
                not mission.turn_in_npc
                and not mission.turn_in_on_public_move
                and not mission.arrival_scene
                and not mission.turn_in_on_move
                and not mission.read_message
                and not mission.personal_level_report
            ) or (not preceding and not mission.npc):
                raise ValueError("unverified_handoff")
            starts = (
                set().union(*(available_endpoints[parent] for parent in preceding))
                if preceding
                else {mission.npc.area.position}
            )
            source = (
                trial[mission.npc.scene_class]
                if mission.npc and mission.npc.scene_class != mission.scene_class
                else None
            )
            if portal_id := rules[member].letter_portal_id:
                departure = trial[parsed[preceding[0]].scene_class]
                portal = next(p for p in departure.mission_portals if p.portal_id == portal_id)
                try:
                    for start in starts:
                        route_to(departure, start, portal.entrance)
                except AssertionError as error:
                    raise ValueError("no_letter_departure_route") from error
                starts = {portal.destination}
            target_ids = (
                {spawn.server_id for spawn in rules[member].action.loot.spawn}
                if mission.loot and mission.loot.personal_targets
                else set()
            )
            targets = tuple(actor for actor in trial[mission.scene_class].npcs if actor.server_id in target_ids)
            trial_endpoints[member] = {
                walk(
                    trial[mission.scene_class],
                    mission,
                    start,
                    goals[member].kind,
                    source=source,
                    defeat_targets=targets,
                )
                for start in sorted(starts)
            }
            if mission.arrival_scene:
                validate_arrival_scene(mission, trial)
                trial_endpoints[member] = {tuple(trial[mission.arrival_scene].spawn)}
            if mission.turn_in_on_move or mission.remote_arrival_report:
                validate_arrival_walk(mission, trial)
            if mission.remote_arrival_report:
                private = trial[mission.scene_class]
                public = trial[private.exit_to]
                landing = private.exit_position or public.spawn
                try:
                    path = route_to(public, landing, mission.turn_in_npc.area)
                except AssertionError as error:
                    raise ValueError("no_public_report_route") from error
                trial_endpoints[member] = {path[-1] if path else landing}
            trial_silver[member] = available + mission.silver - (mission.pay_silver or 0)
        endpoints.update(trial_endpoints)
        silver.update(trial_silver)
        quests[:] = prior + added
        scenes.update(trial)

    return select_chains(routes, candidates, check, existing=existing)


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


def report_only_dialogue_approvals(root, catalog, details, goals, missions, letters, policy, *, access=None):
    """Select separately opted-in report-only conversations with verified contacts.

    Args:
        root: Mounted numeric resource root.
        catalog: Verified mounted quest graph.
        details: Numeric references of pending server missions.
        goals: Authored objectives by mission ID.
        missions: Already loaded runtime missions.
        letters: Pending independently verified reading sources.
        policy: Operator approvals and local route conditions.
        access: Explicit author access conditions for manual report-only missions.

    Returns:
        Verified candidates and manual family rejections; each candidate remains
        subject to ordinary route and loader checks.
    """
    if not (policy.report_only_dialogues or policy.manual_report_types):
        return set(), {}
    reserved = (
        set(policy.independent)
        | set(policy.dialogue_events)
        | set(policy.reviewed_dialogues)
        | set(policy.choices)
        | set(map(int, policy.conditions.keys() | policy.practice.keys() | policy.catalog_turn_in_triggers.keys()))
    )
    manual = {
        key
        for key in details.keys() - reserved
        if catalog[key][2][0] in policy.manual_report_types
        and goals[key].kind == "speak"
        and catalog[key][2] in REPORT_ONLY_DIALOGUE_TYPES
        and details[key]["AutoAccept"] == "0"
        and int(details[key]["TarNpcDataID0"]) <= 0
    }
    automatic = {
        key
        for key in details.keys() - reserved
        if policy.report_only_dialogues
        and goals[key].kind == "speak"
        and details[key]["AutoAccept"] == "1"
        and report_only_dialogue_npc(catalog[key], details[key]) is not None
    }
    rejected = {}
    for key in manual:
        if report_only_dialogue_npc(catalog[key], details[key]) is None:
            rejected[key] = "report_only_dialogue_condition"
        elif not (access or {}).get(str(key), {}).get("min_level"):
            rejected[key] = "report_only_dialogue_access"
    candidates = automatic | (manual - rejected.keys())

    def review(keys):
        """Return independently verified members and reasons for one partition."""
        refusals = review_report_only_dialogues(root, catalog, details, keys)
        return {key: refusals.get(key) for key in keys}

    checks, conflicts = _read_partitioned(candidates, review)
    rejected.update(
        {
            key: checks[key]
            if checks[key].startswith("report_only_dialogue_")
            else "report_only_dialogue_" + checks[key]
            for key in manual & checks.keys()
            if checks[key]
        }
    )
    rejected.update({key: "report_only_dialogue_source_conflict" for key in manual & conflicts})
    verified = {key for key, reason in checks.items() if reason is None}
    incoming = predecessor_links(catalog, verified)
    approved = set()
    for key in verified:
        parent = next(iter(incoming[key]))
        city = int(details[key]["ComitNpcSceneID"])
        if parent in missions:
            previous = missions[parent]
            if (
                previous.scene_class == city
                and previous.auto_accept_next is None
                and not previous.enter_scene_on_turn_in
                and (
                    previous.read_message
                    or previous.turn_in_npc is not None
                    and previous.turn_in_npc.data_id is not None
                    and previous.turn_in_npc.scene_class == city
                )
            ):
                approved.add(key)
        elif parent in letters or (
            parent in details
            and int(details[parent]["ComitNpcSceneID"]) == city
            and int(details[parent]["ComitNpcDataID"]) > 0
        ):
            approved.add(key)
    for key in (manual & verified) - approved:
        rejected[key] = "report_only_dialogue_dependency"
    return approved, rejected


def review_letter_walks(root, catalog, details, goals, routes, policy):
    """Derive stationary ground walks without per-mission approvals.

    The route must point back to the exact issuing letter. The mounted actor
    lifetime and dialogue remain mandatory even when flight flags are absent.

    Args:
        root: Mounted resources.
        catalog: Checked incoming and outgoing source links.
        details: Combined contact and action fields of pending server missions.
        goals: Author objective groups.
        routes: Candidate dependency routes before terrain validation.
        policy: Operator approvals for the batch.

    Returns:
        Verified objective IDs. Invalid or conflicting source rows stay held.
    """
    if not policy.ground_stationary_letters:
        return set()
    candidates = {
        key
        for key, route in routes.items()
        if goals[key].kind == "reach"
        and catalog[key][2] == (12, 5)
        and route.source == "automatic"
        and not route.blocked
        and len(route.parents) == 1
        and not route.fields.keys() - {"automatic_from", "letter_portal_id", "temporary_report"}
        and route.fields.get("automatic_from") == [{"mission_id": route.parents[0], "column": "NextMisID0"}]
        and catalog[route.parents[0]][1] == {"NextMisID0": key}
        and public_report_walk_npcs(catalog[key][2], details[key], grounded_if_unspecified=True)
    }

    def review(keys):
        """Check candidate groups together while isolating inconsistent evidence."""
        approved = verify_public_walk_reports(
            root, catalog, {k: details[k] for k in keys}, grounded_if_unspecified=keys
        )
        return {key: key in approved for key in keys}

    checks, _ = _read_partitioned(candidates, review)
    return {key for key, approved in checks.items() if approved}


def assemble(baseline, document, admissions, profiles, *, source_review=None, encounters=None):
    """Infer static rules, then release the subset reached on the actual terrain.

    Args:
        baseline: Original complete missing-mission inspection with numeric references.
        document: Balance plan including the explicitly reviewed starting profile.
        admissions: Local policy for independent introductions.
        profiles: Complete profile list with the explicit offers already loaded.
        source_review: Optional external fingerprinted target and ground evidence.
        encounters: Optional authored battle plan used to build the private scenes.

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
    missions = parse_missions(quests)
    configured = set(missions)
    bag = parse_bag(settings.get("bag"))
    server = {key for key, (client, _, _) in catalog.items() if not client}
    if server & configured != (server - initial.keys()) | set(map(int, plan.offers)):
        raise ValueError("World must contain exactly the existing offers from the balance plan")
    pending = initial.keys() - configured
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", pending, ("AutoAcceptTrigerType",)) if pending else {}
    contacts = read_mission_contacts(root, pending) if pending else {}
    details = {key: rows[key] | triggers[key] | contacts[key] for key in pending}
    policy = admissions.remaining(plan.offers)
    letters = read_letter_sources(root, {k for k in pending if goals[k].kind == "read_message"}, catalog=catalog)
    verified_letters = frozenset(k for k, entry in letters.items() if entry["reason"] is None)
    level_sources = (
        read_personal_level_sources(root, {key for key in pending if goals[key].kind == "reach_level"}, catalog=catalog)
        if policy.personal_level_reports
        else {}
    )
    personal_levels = {
        key: entry["raw_level"]
        for key, entry in level_sources.items()
        if entry["reason"] is None and (goals[key].stage, goals[key].level) == (entry["stage"], entry["level"])
    }
    for key in level_sources.keys() - personal_levels.keys():
        if level_sources[key]["reason"] is None:
            level_sources[key]["reason"] = "goal_threshold_mismatch"
    report_only, manual_report_rejections = report_only_dialogue_approvals(
        root, catalog, details, goals, missions, verified_letters, policy, access=plan.access
    )
    dependencies = resolve_routes(
        catalog,
        details,
        policy,
        configured,
        root=root,
        steps=rows,
        letters=verified_letters,
        report_only_dialogues=report_only,
        access=plan.access,
        personal_levels=personal_levels.keys(),
        dialogues={key for key in pending if goals[key].kind == "speak"},
    )
    if encounters:
        selected_steps = {
            key: route.fields["client_steps"][0]
            for key, route in dependencies.items()
            if len(route.fields.get("client_steps", ())) == 1
            and str(route.fields["client_steps"][0]) in encounters.actors
            and goals[key].kind == "speak"
            and len(route.parents) == 1
        }
        if selected_steps:
            ids = set(selected_steps.values()) | {dependencies[key].parents[0] for key in selected_steps}
            sources = read_mission_contacts(root, ids)
            settings_by_step = localized_rows(root, "MisBase", ids, ("AutoAcceptTrigerType",))
            chain_rows = details | {k: rows[k] | sources[k] | settings_by_step[k] for k in ids}
            for key, step in selected_steps.items():
                dependencies[key] = report_encounter(
                    key,
                    encounters.actors[str(step)],
                    catalog,
                    chain_rows,
                    dependencies[key],
                    plan.access,
                    inherited_client_limits=encounters.inherited_client_limits,
                )
    for key, reason in manual_report_rejections.items():
        if not dependencies[key].blocked:
            dependencies[key] = replace(dependencies[key], blocked=reason)
    for key in review_letter_walks(root, catalog, details, goals, dependencies, policy):
        route = dependencies[key]
        dependencies[key] = replace(route, fields=route.fields | {"grounded_if_unspecified": True})
    portals = {key for key, route in dependencies.items() if route.fields.get("portal_entry")}
    destinations = locate_mission_destinations(root, portals, catalog=catalog) if portals else {}
    objectives = {
        key: (goals[key].kind, goals[key].counts)
        for key in pending
        if policy.open_defeats and goals[key].kind in ("defeat", "collect_defeat_drops", "combat_encounter")
    }
    defeat_rows = defeat_catalog(root, set(objectives), links=catalog) if objectives else None
    source_planner = None
    if objectives and source_review is not None:
        from quest_source_spawns import source_spawn_planner

        source_planner = source_spawn_planner(
            root, source_review, defeat_rows, details, objectives, policy.open_defeats
        )
    open_defeats = plan_open_defeats(
        defeat_rows, scenes, objectives, policy.open_defeats, source_planner=source_planner
    )
    candidates, reasons = {}, {}
    for key in sorted(pending):
        if (blocked := dependencies[key].blocked) and blocked.startswith(SKIP_ACTION_PREFIXES):
            reasons[key] = blocked
            continue
        try:
            route = dependencies[key]
            fields = route.fields
            if encounters and str(key) in encounters.actors:
                if goals[key].kind != "combat_encounter":
                    raise ValueError("unverified_encounter_goal")
                fields = encounter_fields(
                    key, encounters.actors[str(key)], catalog[key][2], details[key], route, plan.access.get(str(key))
                )
            if key in letters and key not in verified_letters:
                raise ValueError("letter_" + letters[key]["reason"])
            if key in portals:
                evidence = destinations[key]
                if evidence["reason"] != "portal_confirmed" or evidence["portal_confirmation"] != "successor_target":
                    raise ValueError("unverified_portal")
                fields = fields | {"arrival_scene": evidence["destination_scene"]}
            if goals[key].kind in ("defeat", "collect_defeat_drops") and key in open_defeats:
                if open_defeats[key]["reason"] != "ready":
                    raise ValueError(open_defeats[key]["reason"])
                fields = fields | open_defeats[key]["offer"]
            if goals[key].kind == "refine_gear":
                fields = workshop_offer(key, goals[key], route, details[key], missions, bag.refinement if bag else None)
            offer = infer_offer(
                goals[key],
                catalog[key][2],
                details[key],
                independent=dependencies[key].source in ("root", "story_entry"),
                conditions=fields,
            )
        except ValueError as error:
            reasons[key] = str(error)
        else:
            candidates[key] = offer.model_dump(exclude_defaults=True)
    proposed = document | {"offers": document["offers"] | {str(k): v for k, v in candidates.items()}}
    draft = compile_balance(baseline, proposed)
    steps = {step for offer in candidates.values() for step in offer.get("client_steps", ())}
    if steps:
        step_contacts = read_mission_contacts(root, steps)
        step_triggers = localized_rows(root, "MisBase", steps, ("AutoAcceptTrigerType",))
        details.update({key: step_contacts[key] | step_triggers[key] for key in steps})
    actors = localized_rows(root, "NpcAttr", None, ("Level", "ForceId", "DialogRadius")) if candidates else {}
    dialogue_events = frozenset(
        key
        for key in candidates
        if dependencies[key].fields.get("dialogue_event")
        and dependencies[key].fields.get("event_id") == key
        and not dependencies[key].blocked
    )
    choices = {
        key: (route.fields["choose_branch"]["left_mission_id"], route.fields["choose_branch"]["right_mission_id"])
        for key, route in dependencies.items()
        if route.fields.get("choose_branch") and not route.blocked
    }
    completion_dialogues = frozenset(
        key
        for key in candidates
        if dependencies[key].source == "catalog_turn_in_trigger" and not dependencies[key].blocked
    )
    reviewed_dialogues = frozenset(
        key for key in candidates if dependencies[key].fields.get("reviewed_dialogue") and not dependencies[key].blocked
    )
    tables = MissionTables(
        catalog,
        rows,
        details,
        actors,
        dialogue_events=dialogue_events,
        defeats=defeat_rows,
        completion_dialogues=completion_dialogues,
        story_entries=frozenset(
            key for key in candidates if dependencies[key].fields.get("story_entry") and not dependencies[key].blocked
        ),
        choices=choices,
        reviewed_dialogues=reviewed_dialogues,
        letters=verified_letters,
        escorts=load_escort_prerequisites(
            root,
            escort_routes(catalog, {key for key, fields in candidates.items() if fields.get("escort")}),
            catalog=catalog,
        ),
        report_only_dialogues=frozenset(
            key
            for key in report_only
            if key in candidates
            and dependencies[key].fields.get("report_only_dialogue")
            and not dependencies[key].blocked
        ),
        personal_levels=personal_levels,
    )
    progression = (settings.get("progression") or {}).get("automatic") if policy.manual_report_types else None
    maximum_level = AutomaticProgression.parse(progression).server_level if progression else None
    admitted, held = bind_chains(
        root, dependencies, goals, candidates, draft, scenes, quests.copy(), tables, maximum_level=maximum_level
    )
    reasons.update(held)
    released = {str(key): candidates[key] for key in admitted}
    combined = document | {"offers": document["offers"] | released}
    local = {key: dependencies[key].parents for key in reasons if dependencies[key].source in ("local", "story_entry")}
    graph = summarize_graph(catalog, set(reasons), configured | set(admitted), local=local)
    routes = blocked_routes({"mission_id": key, **row} for key, row in graph.items())
    for key, report in open_defeats.items():
        report["admission"] = reasons.get(key, "admitted")
    return combined, {
        **(
            {
                "personal_level_reports": {
                    key: entry | {"admission": reasons.get(key, "admitted")} for key, entry in level_sources.items()
                }
            }
            if admissions.personal_level_reports
            else {}
        ),
        **({"open_defeats": open_defeats} if admissions.open_defeats is not None else {}),
        "frontier": routes,
        "forecast": forecast_dependencies(dependencies, reasons, configured | set(admitted)),
        "previous": len(plan.offers),
        "matched": len(candidates),
        "dependencies": dict(Counter(route.source for route in dependencies.values()).most_common()),
        "admitted_routes": {key: asdict(dependencies[key]) for key in admitted},
        "added": admitted,
        "remaining": len(reasons),
        "reasons": dict(Counter(reasons.values()).most_common()),
        "pending": {
            key: {
                "goal": goals[key].kind,
                "reason": reasons[key],
                "offer": candidates.get(key),
                "dependency": asdict(dependencies[key]),
            }
            for key in sorted(reasons)
        },
    }


def main():
    """Export a new profile overlay and separate diagnostics, without opening a database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Complete original report with numeric references")
    parser.add_argument("--balance", type=Path, required=True, help="Original commented quest balance TOML")
    parser.add_argument(
        "--policy", type=Path, required=True, help="Local approvals and missing dependency fields in TOML"
    )
    parser.add_argument("--profile", type=Path, required=True, action="append", help="Existing world input, in order")
    parser.add_argument(
        "--source-spawn-review", type=Path, help="External fingerprinted offline target audit with ground checks"
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for rules and audit inputs")
    args = parser.parse_args()
    try:
        baseline = read_json_profile(args.baseline)
        source = args.balance.read_text(encoding="utf-8-sig")
        document = tomlkit.parse(source)
        root = resolve_scenario(ConfigFiles.load(args.profile)).get("game_profession_cdn_root")
        if root is None:
            raise ValueError("Missing world catalog root")
        materialize_levels(document, root)
        policy = Admissions.model_validate(read_profile_document(args.policy))
        source_review = read_json_profile(args.source_spawn_review) if args.source_spawn_review else None
        with redirect_stdout(sys.stderr):
            combined, result = assemble(baseline, document.unwrap(), policy, args.profile, source_review=source_review)
        draft = compile_balance(baseline, combined)
        for key in result["added"]:
            document["offers"][str(key)] = combined["offers"][str(key)]
        export_toml(args.output_dir, draft)
        (args.output_dir / "balance.toml").write_text(document.as_string(), encoding="utf-8")
        (args.output_dir / "batch.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            {key: value for key, value in result.items() if key not in {"pending", "frontier", "admitted_routes"}}
        )
    )


if __name__ == "__main__":
    main()
