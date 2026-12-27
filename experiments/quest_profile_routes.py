"""Describe the mounted scene transitions and outstanding proofs of a quest history."""

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from itertools import pairwise

from acceptance_navigation import route_to

from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_game import scene_instance_routes
from pwm.game.global_missions import parse_mission_npc


def combat_by_mission(combat):
    """Read each quest's stable configured roster for profile comparison."""
    result = defaultdict(list)
    for target in (combat or {}).get("targets", []):
        if mission_id := target.get("requires_mission"):
            result[mission_id].append(target)
    return {key: sorted(targets, key=lambda row: (row["scene_class"], row["server_id"])) for key, targets in result.items()}


def changed_rules(before, after, *, before_targets=None, after_targets=None):
    """Identify added and removed rules and different effective missions and rosters."""
    before_targets, after_targets = before_targets or {}, after_targets or {}
    changes = {}
    for key in sorted(before.keys() | after.keys()):
        if key not in before:
            changes[key] = ["added"]
        elif key not in after:
            changes[key] = ["removed"]
        else:
            fields = []
            if before[key] != after[key]:
                fields.append("mission_rule")
            if before_targets.get(key) != after_targets.get(key):
                fields.append("combat")
            if fields:
                changes[key] = fields
    return changes


def dependent_missions(profiles, changes):
    """Expand direct profile changes to routes whose admission can use them."""
    dependents = defaultdict(set)
    for missions in profiles:
        for key, quest in missions.items():
            access, copy, trade = quest.access, quest.copy_scene, quest.trade_prerequisite
            dependencies = set(quest.prerequisites) | set(quest.excluded_missions) | set(quest.choice or ())
            dependencies.update((
                quest.choice_prerequisite, quest.legacy_predecessor_id, quest.paired_mission_id,
                quest.arrival_route, quest.exclusive_arrival, quest.report_at_temporary_contact,
                quest.legacy_admission.prerequisite_id if quest.legacy_admission else None,
                trade.mission_id if trade else None,
            ))
            if access:
                dependencies.update(access.mission_ids)
            if copy:
                dependencies.update(copy.excluded_missions)
            for parent in dependencies - {None, key}:
                dependents[parent].add(key)
            if quest.auto_accept_next is not None:
                dependents[key].add(quest.auto_accept_next)
    visited = set(changes)
    pending = deque(visited)
    while pending:
        added = dependents[pending.popleft()] - visited
        visited.update(added)
        pending.extend(added)
    return visited.difference(changes)


def public_path(scenes, origin, destination):
    """Find a public Feitian route without assuming an unaudited relocation."""
    if origin not in scenes or destination not in scenes:
        return None
    pending = deque([(origin,)])
    visited = {origin}
    while pending:
        path = pending.popleft()
        if path[-1] == destination:
            return path
        scene = scenes[path[-1]]
        if not scene.supports_public_return:
            continue
        for route in sorted(scene.feitian_routes, key=lambda route: route.destination_scene):
            neighbor = route.destination_scene
            if neighbor in scenes and neighbor not in visited and scenes[neighbor].supports_public_return:
                visited.add(neighbor)
                pending.append((*path, neighbor))
    return None


def walk_to_contact(scene, start, area, limit):
    """Check a bounded walk using the mounted server movement rules.

    Walking on a supported floor remains possible under water even when
    swimming is disabled. The scene checks both support and obstacles.

    Args:
        scene: Mounted scene with its active movement policy.
        start: Last confirmed coordinates.
        area: Ground contact to verify.
        limit: Maximum explored positions for this approach.

    Returns:
        Evidence of the route, or why this check could not verify one.
    """
    if scene.ground is None or not scene.require_ground_contact:
        return {"status": "ground_unverified", "scene_class": scene.class_id}
    if not scene.accepts_saved_position(start, scene.ground_profile):
        return {"status": "position_unverified", "scene_class": scene.class_id, "position": list(start)}
    try:
        steps = route_to(scene, start, area, max_positions=limit)
    except (AssertionError, ValueError):
        return {"status": "walk_search_limited", "scene_class": scene.class_id, "target": list(area.position)}
    return {"status": "checked_walk", "scene_class": scene.class_id, "waypoints": steps, "end": steps[-1] if steps else start}


def walk_public_path(scenes, path, start, target, limit):
    """Check the proposed route first, then try distinct public landings.

    A scene can have disconnected shores. A failed walk from one landing does
    not rule out a different entrance to that same map. Only a public marker
    reached on foot can introduce another landing into the search.

    Args:
        scenes: Mounted scenes by class.
        path: Preferred public scene sequence, including both endpoints.
        start: Last confirmed position on the starting map.
        target: Contact area on the final map, or None for transit only.
        limit: Search budget for each grounded approach.

    Returns:
        A verified itinerary or the first failure on the preferred route.
    """
    attempts = {}

    def approach(key, position, area):
        """Reuse identical walking attempts across candidate itineraries.

        Args:
            key: Source scene class.
            position: Verified starting point in that scene.
            area: Marker or final contact to reach.

        Returns:
            Walk evidence for this exact position and contact.
        """
        signature = (key, tuple(position), tuple(area.position), area.radius)
        if signature not in attempts:
            attempts[signature] = walk_to_contact(scenes[key], position, area, limit)
        return attempts[signature]

    first = check_itinerary(scenes, path, start, target, approach)
    if first["status"] == "checked_walk" or not scenes[path[0]].supports_public_return:
        return first
    destination = path[-1]
    pending = deque([(path[0], start, [])])
    visited = {(path[0], tuple(start))}
    while pending:
        source, position, legs = pending.popleft()
        for route in sorted(
            scenes[source].feitian_routes,
            key=lambda rule: (rule.destination_scene != destination, rule.destination_scene),
        ):
            key = route.destination_scene
            landing = (key, route.destination)
            if landing in visited or key not in scenes or not scenes[key].supports_public_return:
                continue
            if not scenes[key].accepts_entry_position(route.destination, scenes[key].ground_profile):
                continue
            walk = approach(source, position, route.entrance)
            if walk["status"] == "checked_walk":
                visited.add(landing)
                leg = walk | {"destination_scene": key, "landing": list(route.destination)}
                path_legs = [*legs, leg]
                if key == destination:
                    finish = (
                        approach(key, route.destination, target)
                        if target
                        else {"status": "checked_walk", "end": route.destination}
                    )
                    if finish["status"] == "checked_walk":
                        itinerary = [path[0], *(step["destination_scene"] for step in path_legs)]
                        return finish | {"legs": path_legs, "public_route": itinerary}
                pending.append((key, route.destination, path_legs))
    return first


def check_itinerary(scenes, path, start, target, approach):
    """Verify the preferred sequence before considering any alternate landings.

    Args:
        scenes: Public scene registry.
        path: Scene classes in the proposed order.
        start: Last position on the first scene.
        target: Optional final contact.
        approach: Bounded walking check for one scene, position and contact.

    Returns:
        Ordered legs with the checked endpoint or first failed transition.
    """
    legs, position = [], start
    for origin, destination in pairwise(path):
        source = scenes[origin]
        transfer = next(route for route in source.feitian_routes if route.destination_scene == destination)
        walk = approach(origin, position, transfer.entrance)
        legs.append(walk | {"destination_scene": destination, "landing": list(transfer.destination)})
        if walk["status"] != "checked_walk":
            return walk | {"legs": legs}
        position = transfer.destination
        target_scene = scenes[destination]
        if not target_scene.accepts_entry_position(position, target_scene.ground_profile):
            return {"status": "landing_unverified", "scene_class": destination, "legs": legs}
    if target is None:
        return {"status": "checked_walk", "legs": legs, "end": position}
    finish = approach(path[-1], position, target)
    return finish | {"legs": legs}


def arrival_walk(quest, scenes, cursor, entry, report, limit):
    """Trace a private destination and its optional return to a public contact.

    Args:
        quest: Assignment with an arrival scene.
        scenes: Mounted scenes by class.
        cursor: Position after reaching the source or resuming inside the room.
        entry: Current scene class.
        report: Class where payment is made.
        limit: Search budget for a mandatory local objective.

    Returns:
        The starting point for the final report or evidence for the failed approach.
    """
    room = scenes[quest.arrival_scene]
    if entry != room.class_id:
        cursor = room.spawn
    if not room.accepts_entry_position(cursor, room.ground_profile):
        return {"status": "landing_unverified", "scene_class": room.class_id}
    observations = {}
    area = quest.arrival_return_area or (quest.action if quest.turn_in_on_move else None)
    if area is not None:
        objective = walk_to_contact(room, cursor, area, limit)
        observations["objective"] = objective
        if objective["status"] != "checked_walk":
            return {"status": objective["status"], **observations}
        cursor = objective["end"]
    if report != room.class_id:
        if room.exit_to != report or report not in scenes:
            return {"status": "report_transfer_unverified", **observations}
        cursor = room.exit_position or scenes[report].spawn
        if not scenes[report].accepts_entry_position(cursor, scenes[report].ground_profile):
            return {"status": "landing_unverified", "scene_class": report, **observations}
    return {"status": "checked_walk", "end": cursor, **observations}


def saved_copy_route(quest, missions, scenes, stages, position, phase):
    """Resolve the resumption of a saved personal story before public travel.

    The snapshot lacks the server's explicitly bound branch, so only a single
    accepted script in this room can establish ownership.

    Args:
        quest: First assignment in the selected history.
        missions: Mounted assignments used to check other accepted scripts.
        scenes: Mounted scenes by class.
        stages: Stored mission states.
        position: Exact saved position inside the objective scene.
        phase: Zero-based next event recorded by the server.

    Returns:
        Resumption details or None, followed by any unverified scene reason.
    """
    copy = quest.copy_scene
    room = scenes[copy.scene_class]
    owners = [
        key for key, stage in stages.items()
        if stage == ACCEPTED and key in missions and (script := missions[key].copy_scene) is not None
        and script.scene_class == room.class_id and script.events
    ]
    if (
        owners != [quest.mission_id] or not room.personal_copy or not room.require_ground_contact
        or type(phase) is not int or not 0 <= phase < len(copy.events) + bool(copy.defeat_targets)
    ):
        return None, {"reason": "scripted_copy_branch_unverified", "scene_class": room.class_id}
    if position is None or not room.accepts_entry_position(position, room.ground_profile):
        return None, {"reason": "position_unverified", "scene_class": room.class_id}
    source_id = quest.copy_source_scene_class
    source = scenes.get(source_id)
    landing = copy.return_position or (source.spawn if source is not None else None)
    if (
        source is None or room.exit_to != source_id or not source.require_ground_contact
        or not source.accepts_entry_position(landing, source.ground_profile)
    ):
        return None, {"reason": "landing_unverified", "scene_class": source_id}
    return {
        "kind": "saved_scripted_copy", "scene_class": room.class_id, "phase": phase,
        "return_scene": source_id, "return_position": landing,
    }, None


def terrain_step(quest, scenes, movement, position, entry, report, stage, limit, *, copy_resume=None):
    """Check grounded stations that have a concrete approach within the proposed route.

    Args:
        quest: Assignment with any saved recipient already restored.
        scenes: Mounted worlds and personal rooms by class.
        movement: Public scene IDs up to the admission contact.
        position: Last confirmed coordinates before this step.
        entry: Class of the initial contact.
        report: Class where this step settles.
        stage: Stored mission stage, if any.
        limit: Search budget per grounded approach.
        copy_resume: Validated saved personal story and its landing, when applicable.

    Returns:
        Checked endpoints and observations, or the first unverified leg.
    """
    if movement is None or position is None:
        return {"status": "public_transfer_unverified"}
    entrance = quest.turn_in_npc if stage == COMPLETED and quest.turn_in_npc else quest.npc
    entry_area = entrance.area if entrance is not None and entrance.scene_class == entry else None
    if quest.arrival_scene is not None and stage != COMPLETED and entry == quest.scene_class:
        entry_area = quest.arrival_contact
    if entry_area is None and stage != COMPLETED and not quest.airborne_survey and quest.scene_class == entry:
        entry_area = quest.action
    checked = (
        {"status": "checked_walk", "scene_class": entry, "end": position, "waypoints": []}
        if copy_resume is not None else walk_public_path(scenes, movement, position, entry_area, limit)
    )
    observations = {"entrance": checked}
    if checked["status"] != "checked_walk":
        return {"status": checked["status"], **observations}
    cursor = checked["end"]
    if quest.arrival_scene is not None and stage != COMPLETED:
        arrival = arrival_walk(quest, scenes, cursor, entry, report, limit)
        observations["arrival"] = arrival
        if arrival["status"] != "checked_walk":
            return {"status": arrival["status"], **observations}
        entry, cursor = report, arrival["end"]
    elif stage != COMPLETED and (copy := quest.copy_scene) is not None:
        room = scenes.get(copy.scene_class)
        if room is None:
            return {"status": "objective_scene_missing", **observations}
        phase = copy_resume["phase"] if copy_resume is not None else 0
        if copy_resume is None:
            cursor = room.spawn
        visits = []
        for event in copy.events[phase:]:
            if event.interaction is None:
                continue
            visit = walk_to_contact(room, cursor, event.interaction, limit)
            visits.append(visit)
            if visit["status"] != "checked_walk":
                return {"status": visit["status"], **observations, "copy_stations": visits}
            cursor = visit["end"]
        if copy_resume is not None:
            entry, cursor = copy_resume["return_scene"], copy_resume["return_position"]
        else:
            cursor = copy.return_position or scenes[entry].spawn
        observations["copy_stations"] = visits
    elif stage != COMPLETED and quest.action is not None and not quest.airborne_survey and quest.scene_class == entry:
        objective = walk_to_contact(scenes[entry], cursor, quest.action, limit)
        observations["objective"] = objective
        if objective["status"] != "checked_walk":
            return {"status": objective["status"], **observations}
        cursor = objective["end"]
    if stage != COMPLETED and (commission := quest.guild_commission) is not None:
        cursor = (
            tuple(commission.entry_npc.position) if commission.entry_scene == entry else scenes[entry].spawn
        )
    if quest.airborne_survey:
        observations["flight"] = "movement_receipt_required"
    recipient = None if quest.auto_report_stations else quest.turn_in_npc
    if recipient is not None and recipient.area is not None:
        if report != entry and quest.copy_scene is None:
            return {"status": "report_transfer_unverified", **observations}
        if report == entry:
            approach = walk_to_contact(scenes[report], cursor, recipient.area, limit)
            observations["report"] = approach
            if approach["status"] != "checked_walk":
                return {"status": approach["status"], **observations}
            cursor = approach["end"]
    return {"status": "checked_walk", "end": cursor, **observations}


def saved_admission(quest, stages):
    """Match the server's receipt for a pending assignment on a replaced route.

    Args:
        quest: Assignment whose predecessor may have changed.
        stages: Snapshot of the role's journal at this step.

    Returns:
        The prior admission when no current predecessor has been paid, otherwise None.
    """
    prior = quest.legacy_admission
    if (
        prior is not None
        and stages.get(quest.mission_id) in (ACCEPTED, COMPLETED)
        and stages.get(prior.prerequisite_id) == TURNED_IN
        and not any(stages.get(parent) == TURNED_IN for parent in quest.prerequisites)
    ):
        return prior
    return None


def report_profile(missions, quest, stages, selections):
    """Project the recipient and location of a dialogue on the selected route.

    Args:
        missions: Mounted assignments by ID.
        quest: Current step of the proposed history.
        stages: Receipts already earned by this role.
        selections: Answers committed in the role's journal.

    Returns:
        A view of this step for movement checks, without changing its mounted rule.
    """
    recipient = None
    if quest.choice_alternative:
        parent = quest.choice_prerequisite
        if quest.speak and selections.get(parent) == quest.mission_id:
            recipient = missions[parent].turn_in_npc
    elif prior := saved_admission(quest, stages):
        recipient = prior.turn_in_npc
    if recipient is None:
        return quest
    if not quest.speak:
        return replace(quest, turn_in_npc=recipient)
    return replace(
        quest, scene_class=recipient.scene_class, npc=recipient, turn_in_npc=recipient, action=recipient.area,
    )


def admission(quest, stages, automatic, selections):
    """Identify whether the step starts now or resumes an existing acceptance."""
    key = quest.mission_id
    if source := automatic.get(key):
        return {"kind": "automatic", "mission_id": source}
    if stages.get(key) == COMPLETED:
        return {"kind": "saved_completion"}
    if stages.get(key) == ACCEPTED:
        return {"kind": "active"}
    if quest.client_accept is not None:
        return {"kind": "client", "logic_id": quest.client_accept.logic_id}
    if quest.choice_prerequisite is not None and (
        not quest.choice_alternative or selections.get(quest.choice_prerequisite) == key
    ):
        return {"kind": "choice", "mission_id": quest.choice_prerequisite}
    if quest.npc is not None:
        return {"kind": "contact", "npc_data_id": quest.npc.data_id}
    if quest.deliver_on_arrival:
        return {"kind": "scene_acknowledgement"}
    return {"kind": "scene_offer"}


def requirements(quest, state, *, day=None, daily_attempts=()):
    """Expose external actions, separately from facts in the selected role's mission history."""
    result = []
    if quest.paired_mission_id is not None:
        result.append({"kind": "other_active_role", "mission_id": quest.paired_mission_id, "stage": ACCEPTED})
    if quest.guild_commission is not None:
        result.append({"kind": "guild_membership_and_personal_participation"})
    if quest.mentor_result is not None:
        result.append({"kind": "authorized_mentor_participant_and_result"})
    if getattr(quest, "dungeon_thresholds", ()):
        result.append({"kind": "daily_group_results"})
    if quest.home_objective is not None:
        result.append({"kind": "home_operation", "operation": quest.home_objective.operation})
    if quest.airbus_prerequisite is not None:
        result.append({"kind": "airbus_arrival", "line_id": quest.airbus_prerequisite})
    if quest.arrival_scene is not None and state != COMPLETED:
        result.append({"kind": "scene_acknowledgement", "scene_class": quest.arrival_scene})
    if quest.ready_for_ascension is not None:
        result.append({"kind": "ascension_readiness", "level": quest.ready_for_ascension})
    if quest.reach_cultivation is not None:
        result.append({"kind": "cultivation_rank", "rank": quest.reach_cultivation})
    if (operation := quest.character_objective) is not None and state != COMPLETED:
        operation_details = {"kind": "character_operation", "operation": operation.kind, "target": operation.target}
        if operation.item_id is not None:
            operation_details["item_id"] = operation.item_id
        result.append(operation_details)
    result.extend(
        {"kind": kind}
        for kind, requirement in (
            ("sworn_expedition", quest.sworn_expedition),
            ("activity_match", quest.activity_match),
            ("guild_circle", quest.guild_circle),
        )
        if requirement is not None
    )
    if state != COMPLETED:
        result.extend(
            {"kind": kind}
            for kind, requirement in (
                ("mount_ride", quest.mount_ride),
                ("life_skill_rank", quest.life_skill_rank),
                ("movement_checkpoint", quest.movement_checkpoint),
                ("fireworks", quest.fireworks),
                ("trail", quest.trail),
            )
            if requirement is not None
        )
        if quest.observe_sequence:
            result.append({"kind": "ordered_observations", "count": len(quest.observe_sequence)})
        if quest.wait_for_world_reset:
            result.append({"kind": "world_day_reset"})
    if quest.refine_gear is not None or quest.refinement_prerequisite is not None:
        result.append({"kind": "verified_equipment_refinement"})
    if quest.area_prerequisite is not None and (state != COMPLETED or not quest.area_after_entry):
        result.append({"kind": "client_area_receipt", "mission_id": quest.area_prerequisite.area_mission_id})
    result.extend(
        {"kind": "ordered_pickup_receipt", "mission_id": step.pickup_mission_id}
        for step in quest.pickup_steps
        if state != COMPLETED or not quest.owns_pickup_step
    )
    if quest.report_at_temporary_contact is not None:
        result.append({"kind": "temporary_report", "provider_mission_id": quest.report_at_temporary_contact})
    if quest.repeat_daily:
        cycle = {"kind": "daily_attempt", "calendar": "world_day", "starts_per_day": 1}
        if day is not None:
            cycle["world_day"] = day
            cycle["used"] = quest.mission_id in daily_attempts
        result.append(cycle)
    if quest.offer_window is not None:
        result.append({"kind": "offer_window", "start": quest.offer_window.starts_at, "end": quest.offer_window.ends_at})
    return result


def auto_follow_up(missions, stages, quest, profession, level, *, selected=None, paid_trade_steps=()):
    """Apply the supported automatic enrollment gates without granting advancement."""
    following = missions.get(selected if selected is not None else quest.auto_accept_next)
    if following is None or following.mission_id in stages:
        return None
    if (
        following.area_prerequisite is not None and (selected is not None or not following.area_after_entry)
        or following.entry_items
        or following.item_operation is not None and following.item_operation.has_entry
        or following.prerequisites and not (selected is not None and following.choice_alternative)
        and not any(stages.get(parent) == TURNED_IN for parent in following.prerequisites)
        or any(parent in stages for parent in following.excluded_missions)
        or following.access is not None and following.access.reasons({"profession": profession, "level": level}, stages)
        or (trade := following.trade_prerequisite) is not None
        and stages.get(trade.mission_id) != TURNED_IN
        and (trade.family_id, trade.mission_id) not in paid_trade_steps
    ):
        return None
    return following


def arrival_exits(scenes, origin, entry, passages, *, check_landings):
    """Walk back through paid personal passages without skipping intermediate rooms.

    Args:
        scenes: Mounted scene templates indexed by class.
        origin: Current personal room.
        entry: Next required contact or objective.
        passages: Child-to-parent links opened on this character's path.
        check_landings: Whether to verify the configured floor at each hop.

    Returns:
        Ordered departure evidence and the first missing receipt or invalid landing.
    """
    visits, current = [], origin
    while current != entry and scenes[current].arrival_only:
        source = scenes[current]
        parent = scenes.get(source.exit_to)
        if parent is None or parent.class_id in visits or parent.class_id == origin:
            return visits, {"reason": "arrival_route_unverified", "scene_class": current}
        if parent.arrival_only and passages.get(current) != parent.class_id:
            return visits, {
                "reason": "private_return_receipt_unverified", "from_scene": current, "to_scene": parent.class_id,
            }
        landing = source.exit_position or parent.spawn
        if check_landings and not parent.accepts_entry_position(landing, parent.ground_profile):
            return visits, {"reason": "landing_unverified", "scene_class": parent.class_id}
        current = parent.class_id
        visits.append(current)
    return visits, None


@dataclass(frozen=True)
class GuildBaseRoute:
    """Describe the configured board and public maps that accept a guild transfer."""

    scene_class: int
    sources: frozenset[int]


def guild_base_route(scenes, missions, *, scene_players):
    """Match the server's admission constraints for a mounted commission board.

    Args:
        scenes: Mounted public and private scene profiles.
        missions: Resolved ordinary missions by ID.
        scene_players: Whether shared roles are enabled.

    Returns:
        Eligible source maps for the unique guild base, or None without a valid board.
    """
    base_ids = {m.scene_class for m in missions.values() if m.guild_commission is not None}
    if not scene_players or len(base_ids) != 1:
        return None
    base = scenes.get(base_ids.pop())
    if base is None or not base.require_ground_contact or base.exit_to not in scenes:
        return None
    admissions, copies, visits = scene_instance_routes(scenes, missions)
    restricted = admissions.keys() | copies | visits
    eligible = frozenset(key for key, scene in scenes.items() if scene.supports_public_return and key not in restricted)
    if base.exit_to not in eligible:
        return None
    return GuildBaseRoute(base.class_id, eligible)


def commission_trip(scenes, guild, origin, rule, limit):
    """Trace the excursion between the board and the turn-in at the same board.

    A public entrance needs the role's recorded return map, whereas a clear
    started at the base can go directly from the board to its private room.

    Args:
        scenes: Mounted scenes by class.
        guild: Configured board and its eligible public maps.
        origin: Public map and position saved at base entry, if known.
        rule: Authored encounter including its entrance and separate room.
        limit: Search budget for walking to the contact, or zero to check transfers.

    Returns:
        Evidence, updated public origin after the excursion and any missing leg.
    """
    room = scenes.get(rule.scene_class)
    entry = rule.entry_scene
    if room is None or room.exit_to != entry or entry not in scenes:
        return {}, origin, "commission_room_unverified"
    contact = parse_mission_npc(rule.entry_npc.model_dump(exclude_none=True), entry)
    leg = {"entry_scene": entry, "return_scene": entry, "entrance_npc": contact.data_id}
    internal = entry == guild.scene_class
    if not internal and (origin is None or entry not in guild.sources):
        return leg, origin, "guild_origin_unverified"
    source, point = (entry, scenes[entry].spawn) if internal else origin
    path = public_path(scenes, source, entry)
    if path is None:
        return leg, origin, "commission_entrance_unverified"
    leg["public_route"] = list(path)
    if limit:
        if point is None:
            return leg, origin, "guild_origin_unverified"
        walk = walk_public_path(scenes, path, point, contact.area, limit)
        leg["entrance"] = walk
        leg["public_route"] = walk.get("public_route", leg["public_route"])
        if walk["status"] != "checked_walk":
            return leg, origin, walk["status"]
        if not room.accepts_entry_position(tuple(rule.spawn), room.ground_profile):
            return leg, origin, "commission_landing_unverified"
    return leg, origin if internal else (entry, contact.area.position), None


def trace_route(
    missions, scenes, steps, origin, initial_stages, *, selections=None, day=None, daily_attempts=(),
    profession=0, level=1, routes=None, terrain_limit=0, position=None, paid_trade_steps=(), home_class_id=None,
    guild=None, primary_class_id=None, copy_event_phases=None,
):
    """Replay the scene assignments and admission modes without executing external actions.

    A receipt may leave the role in a personal room. A subsequent assignment may continue
    in the same room or use its registered exit before looking up another public transfer.

    Args:
        missions: Mounted assignments by ID.
        scenes: Mounted scenes by class.
        steps: One ordered witness for this role.
        origin: Initial scene class from the profession or save.
        initial_stages: Stored mission states.
        selections: Dialogue choices already committed by this role.
        day: Optional current world day.
        daily_attempts: Attempts already consumed today.
        profession: Profession used for automatic admission.
        level: Level available for admission checks.
        routes: Optional cache of public routes shared by witnesses.
        terrain_limit: Search budget per contact, or zero to check transitions only.
        position: Optional saved location in the initial scene.
        paid_trade_steps: Recurring receipts that can satisfy gates.
        home_class_id: Personal house class, when mounted.
        guild: Optional board with its validated public origins.
        primary_class_id: Server's primary map, which also accepts home visits.
        copy_event_phases: Saved next event indices for accepted personal scripts.

    Returns:
        Scene transitions, outstanding requirements and the first unverified step.
    """
    rows, automatic = [], {}
    unverified = None
    stages = dict(initial_stages)
    selections = dict(selections or {})
    copy_event_phases = copy_event_phases or {}
    start, saved_position = origin, position
    guild_origin = None
    passages = {
        missions[key].enter_scene_on_turn_in: missions[key].scene_class
        for key, state in stages.items()
        if state == TURNED_IN and key in missions and missions[key].enter_scene_on_turn_in is not None
    }
    if terrain_limit and position is None and origin in scenes:
        position = scenes[origin].spawn
    routes = routes if routes is not None else {}
    for index, key in enumerate(steps):
        quest = report_profile(missions, missions[key], stages, selections)
        accepted = admission(quest, stages, automatic, selections)
        contact = quest.npc
        entry = contact.scene_class if contact is not None else quest.scene_class
        home_work = quest.home_objective is not None and home_class_id in scenes
        recipient = None if quest.auto_report_stations else quest.turn_in_npc
        copy = quest.copy_scene
        resume = None
        if (
            index == 0 and key in copy_event_phases and copy is not None
            and copy.scene_class == origin and origin in scenes
        ):
            resume, issue = saved_copy_route(quest, missions, scenes, stages, saved_position, copy_event_phases[key])
            if issue:
                unverified = {"mission_id": key, **issue}
            else:
                entry = origin
        elif stages.get(key) == COMPLETED and recipient is not None:
            entry = recipient.scene_class
        elif (
            quest.arrival_scene is not None and origin == quest.arrival_scene and stages.get(key) in (ACCEPTED, COMPLETED)
        ):
            entry = origin
        elif home_work and quest.turn_in_npc is None and stages.get(key) in (ACCEPTED, COMPLETED):
            entry = home_class_id
        departure = None
        arrival = None
        if origin in scenes and entry != origin:
            previous = scenes[origin]
            if guild and origin == guild.scene_class:
                if guild_origin is None:
                    unverified = unverified or {"mission_id": key, "reason": "guild_origin_unverified"}
                else:
                    origin, position = guild_origin
                    guild_origin = None
                    departure = {"kind": "guild_exit", "scene_class": origin}
            elif origin == home_class_id and previous.exit_to in scenes:
                origin = previous.exit_to
                position = previous.exit_position or scenes[origin].spawn
                departure = {"kind": "home_exit", "scene_class": origin}
            elif previous.arrival_only:
                exits, issue = arrival_exits(scenes, origin, entry, passages, check_landings=bool(terrain_limit))
                if issue and unverified is None:
                    unverified = {"mission_id": key, **issue}
                if exits:
                    last = scenes[exits[-2]] if len(exits) > 1 else previous
                    origin = exits[-1]
                    position = last.exit_position or scenes[origin].spawn
                    departure = {"kind": "arrival_exit", "scene_class": origin}
                    if len(exits) > 1:
                        departure["via"] = exits[:-1]
        if home_work and entry == home_class_id and origin != entry:
            house = scenes[home_class_id]
            paths = (
                path
                for gate in (house.exit_to, primary_class_id)
                if gate in scenes and scenes[gate].supports_public_return
                if (path := public_path(scenes, origin, gate)) is not None
            )
            if approach := min(paths, key=len, default=None):
                arrival = {"kind": "home", "public_route": list(approach), "scene_class": entry}
                if terrain_limit and not unverified:
                    walk = walk_public_path(scenes, approach, position, None, terrain_limit)
                    arrival["approach"] = walk
                    arrival["public_route"] = walk.get("public_route", arrival["public_route"])
                    if walk["status"] != "checked_walk":
                        unverified = {"mission_id": key, "reason": walk["status"]}
                origin, position = entry, house.spawn
        if guild and entry == guild.scene_class and origin in guild.sources:
            arrival = {"kind": "guild_base", "source": origin, "scene_class": entry}
            guild_origin = origin, position
            origin, position = entry, scenes[entry].spawn
        if resume is not None:
            movement = (origin,)
        else:
            edge = origin, entry
            if edge not in routes:
                routes[edge] = public_path(scenes, origin, entry)
            movement = routes[edge]
        excluded = set(quest.excluded_missions) | set(quest.access.excluded if quest.access else ())
        blocked = excluded.intersection(automatic)
        if blocked and unverified is None:
            unverified = {"mission_id": key, "reason": "active_automatic_exclusion", "active_missions": sorted(blocked)}
        if movement is None and unverified is None:
            reason = "home_entry_receipt_unverified" if home_work and entry == home_class_id else "public_transfer_unverified"
            unverified = {"mission_id": key, "reason": reason, "from_scene": origin, "to_scene": entry}
        objective = (copy.scene_class if copy else quest.arrival_scene) or quest.scene_class
        report = recipient.scene_class if recipient is not None else quest.arrival_scene or entry
        if resume is not None:
            if recipient is None:
                report = resume["return_scene"]
            elif report != resume["return_scene"]:
                unverified = {"mission_id": key, "reason": "report_transfer_unverified", "scene_class": report}
        if quest.arrival_scene is not None and objective in scenes and not unverified:
            room = scenes[objective]
            if not room.arrival_only or report not in (objective, room.exit_to):
                unverified = {"mission_id": key, "reason": "arrival_route_unverified", "scene_class": objective}
        if home_work:
            objective = home_class_id
            if quest.turn_in_npc is None:
                report = home_class_id
        if quest.transfers_on_accept:
            report = quest.scene_class if quest.turn_in_npc is None else report
        if not unverified and objective not in scenes and not quest.home_objective:
            unverified = {"mission_id": key, "reason": "objective_scene_missing", "scene_class": objective}
        row = {
            "mission_id": key,
            "admission": accepted,
            "public_route": list(movement) if movement is not None and resume is None else None,
            "objective_scene": objective,
            "report_scene": report,
            "requirements": requirements(quest, stages.get(key), day=day, daily_attempts=daily_attempts),
        }
        if resume is not None:
            row["entry"] = resume
            if copy.defeat_targets:
                row["requirements"].append({"kind": "personal_copy_defeat", "target_ids": list(copy.defeat_targets)})
        if arrival is not None:
            row["entry"] = arrival
            access = "authorized_home_access" if arrival["kind"] == "home" else "active_guild_membership"
            row["requirements"].append({"kind": access})
        if quest.guild_commission is not None and stages.get(key) != COMPLETED:
            row["objective_scene"] = quest.guild_commission.scene_class
            if guild and entry == guild.scene_class and not unverified:
                trip, guild_origin, issue = commission_trip(
                    scenes, guild, guild_origin, quest.guild_commission, terrain_limit,
                )
                row["commission"] = trip
                if issue:
                    unverified = {"mission_id": key, "reason": issue}
            elif not unverified:
                unverified = {"mission_id": key, "reason": "guild_board_unverified"}
        if recipient is not None:
            row["report_npc_data_id"] = recipient.data_id
        if departure is not None:
            row["departure"] = departure
        if terrain_limit and not unverified:
            evidence = terrain_step(
                quest, scenes, movement, position, entry, report, stages.get(key), terrain_limit, copy_resume=resume,
            )
            row["terrain"] = evidence
            if evidence["status"] == "checked_walk":
                position = evidence["end"]
                row["public_route"] = evidence["entrance"].get("public_route", row["public_route"])
            else:
                unverified = {"mission_id": key, "reason": evidence["status"]}
        selected = None
        if quest.choice:
            planned = set(quest.choice).intersection(steps[index + 1:])
            selected = selections.get(key)
            if selected is None and len(planned) == 1:
                selected = planned.pop()
                selections[key] = selected
            row["choice"] = {"available": list(quest.choice)}
            if selected is not None:
                row["choice"]["successor"] = selected
        rows.append(row)
        stages[key] = TURNED_IN
        automatic.pop(key, None)
        if following := auto_follow_up(
            missions, stages, quest, profession, level, selected=selected, paid_trade_steps=paid_trade_steps,
        ):
            stages[following.mission_id] = COMPLETED if following.complete_on_accept else ACCEPTED
            automatic[following.mission_id] = key
        if quest.enter_scene_on_turn_in is not None:
            passages[quest.enter_scene_on_turn_in] = quest.scene_class
        origin = quest.enter_scene_on_turn_in or report
        if terrain_limit and origin in scenes and (origin != report or home_work and report != entry):
            position = scenes[origin].spawn
    return {"starting_scene": start, "steps": rows, "first_unverified": unverified}
