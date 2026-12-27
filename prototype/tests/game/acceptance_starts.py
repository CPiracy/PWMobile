"""Run explicitly against a local four-city acceptance profile and disposable accounts."""

import json
import math
import os
import socket
import struct
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from threading import Lock
from time import monotonic, sleep

import pytest
import test_global_game as fixture
from acceptance_clock import AcceptanceClock, soak_enabled
from acceptance_navigation import route_to
from acceptance_profile import load_profile, serve_profile
from loopback_client import integer, pending_packets, position, text
from protocol.fixture_fields import scalar_fields
from quest_xp_supply import reward_receipt, xp_profile_id

from pwm.config.acceptance import acceptance_gaps
from pwm.config.mission_catalog import localized_rows, read_mission_server_rows
from pwm.config.mission_rules import read_mission_rules, select_mission_rules
from pwm.db import combat as combat_store
from pwm.db import missions as mission_store
from pwm.db.refinement import refinement_levels
from pwm.db.titles import load_titles
from pwm.game.global_combat import SKILL_FINISH, TARGET_HP, USE_SKILL
from pwm.game.global_equipment import EQUIPMENT_PACK, load_equipment
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_inventory import BACKPACK, UPDATE_ITEM, USE_ITEM, load_bag
from pwm.game.global_missions import (
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    MISSION_OPERATE_NPC,
    MISSION_PARAM,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
    MISSION_STATE_REQUEST,
    MissionArea,
    mission_target_state,
    parse_missions,
)
from pwm.game.global_mount_skins import (
    MOUNT_DATA,
    MOUNT_MARK,
    MOUNT_MARK_RESULT,
    MOUNT_MOUNT,
    MOUNT_UNMOUNT,
    load_mount_skins,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.lab_refinement import REFINE_EQUIPMENT, REFINE_RESULT

WALK_WINDOW = 20


def leaves_source_scene(mission):
    """Identify continuations that finish in another map.

    A normal scripted or battle copy returns to its source during completion,
    whereas an arrival or profession transfer leaves the character in the
    destination for follow-up objectives.

    Args:
        mission: Authored continuation.

    Returns:
        Whether completing the mission leaves its source scene.
    """
    return (
        mission.arrival_scene is not None
        or mission.transfers_on_accept
        or mission.enter_scene_on_turn_in is not None
        or getattr(mission, "remote_arrival_report", False)
    )


def continuation_choices(choices, profession, automatic):
    """Prioritize eligible side branches before automatic deliveries and transfers.

    Args:
        choices: Authored children of the completed mission.
        profession: Profession of the character following the route.
        automatic: ID of the child automatically accepted on delivery, if any.

    Returns:
        Ordered eligible missions and the rejected profession branches.
    """
    eligible, denied = [], []
    for mission in choices:
        transfer = mission.transfer_profession
        if (
            (mission.copy_scene and profession not in mission.copy_scene.allowed_professions)
            or (mission.client_accept and profession not in mission.client_accept.allowed_professions)
            or (transfer is not None and profession != transfer)
            or (mission.access and mission.access.professions and profession not in mission.access.professions)
        ):
            denied.append(mission)
        else:
            eligible.append(mission)
    eligible.sort(
        key=lambda mission: (
            leaves_source_scene(mission),
            mission.mission_id == automatic,
            mission.mission_id,
        )
    )
    return eligible, denied


def continuation_portal_sources(profiles):
    """Index the public departure scenes of cross-map mission portals.

    Args:
        profiles: Registered scene profiles including non-starting cities.

    Returns:
        Source scene classes grouped by the mission that authorizes entry.
    """
    sources = {}
    for scene in profiles:
        for portal in scene.mission_portals:
            if getattr(portal, "destination_scene", None) is not None:
                sources.setdefault(portal.mission_id, set()).add(scene.class_id)
    return sources


def exit_for_pending_branch(current, exit_to, pending, children, *, portal_sources=None):
    """Choose a private exit only after all local continuation steps are done.

    Args:
        current: Private map where the last objective was completed.
        exit_to: Registered public destination of the leave operation.
        pending: Previously deferred eligible missions of this character.
        children: Known follow-ups of the mission just delivered.
        portal_sources: Explicit public departure maps by mission ID.

    Returns:
        Whether a pending branch requires a return through this exit.
    """
    sources = {mission.copy_source_scene_class for mission in (*pending, *children)}
    for mission in (*pending, *children):
        sources.update((portal_sources or {}).get(mission.mission_id, ()))
    return current not in sources and exit_to in sources


def exit_completed_arrival(
    client, state, mission, web, game, pending, children, copy_assignment, *, portal_sources=None
):
    """Return to a public map when all current private work is finished.

    Args:
        client: Acknowledged loopback connection inside the private map.
        state: Persisted checkpoint after the successful delivery.
        mission: Delivered private arrival or movement objective.
        web: Test world containing persisted mission progress.
        game: Listener providing registered scenes.
        pending: Previously deferred eligible missions.
        children: Known follow-up objectives.
        copy_assignment: Verify ordinary exit assignment and acknowledgment.
        portal_sources: Explicit public departure maps by mission ID.

    Returns:
        Unchanged private checkpoint or the verified exit checkpoint.
    """
    account, role, scene_class, _, _, key = state
    scene = game.scenes[scene_class]
    if not exit_for_pending_branch(scene_class, scene.exit_to, pending, children, portal_sources=portal_sources):
        return state
    destination = game.scenes[scene.exit_to]
    client.send(LEAVE_COPY_SCENE)
    point = copy_assignment(client, state, destination, scene.exit_position or destination.spawn)
    with web.transaction() as database:
        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
    return account, role, destination.class_id, point, mission.mission_id, key


def next_continuation(
    state,
    by_parent,
    missions,
    pending,
    considered,
    *,
    completed_parents=(),
    selected_successors=None,
    portal_sources=None,
):
    """Select one reachable child and retain all other eligible branches.

    A completed manual side branch can reveal further descendants before a
    deferred automatic objective is delivered. Keep the pending queue across
    those descendants and delay scene transfers until other available work
    in the source map has been tested.

    Args:
        state: Current persisted role checkpoint.
        by_parent: Authored children keyed by prerequisite mission.
        missions: All missions in the profile.
        pending: Mutable queue of eligible missions for this character.
        considered: Mutable set of child IDs already added or rejected.
        completed_parents: Earlier completed guide missions to consider initially.
        selected_successors: Committed exclusive choices by parent mission ID.
        portal_sources: Explicit public departure maps by mission ID.

    Returns:
        The next mission or None, followed by newly denied profession branches.

    Raises:
        AssertionError: Pending branches cannot be reached from this checkpoint.
    """
    profession = int(state[5].split(":")[0])
    denied = []
    for parent in (*completed_parents, state[4]):
        choices = [mission for mission in by_parent.get(parent, ()) if mission.mission_id not in considered]
        if choices:
            considered.update(mission.mission_id for mission in choices)
            automatic = missions[parent].auto_accept_next
            if missions[parent].choice is not None:
                automatic = (selected_successors or {}).get(parent)
                assert automatic in missions[parent].choice, (state, parent, "missing committed choice")
                choices = [
                    mission
                    for mission in choices
                    if mission.choice_prerequisite is None or mission.mission_id == automatic
                ]
            eligible, refused = continuation_choices(choices, profession, automatic)
            pending[:0] = eligible
            denied.extend(refused)
    if not pending:
        return None, denied
    available = [
        index
        for index, mission in enumerate(pending)
        if mission.copy_source_scene_class == state[2] or state[2] in (portal_sources or {}).get(mission.mission_id, ())
    ]
    assert available, (state, "pending branches unavailable in current scene", pending)

    def departure_priority(offset):
        """Defer public departures until local or returning tasks have finished."""
        mission = pending[offset]
        cross_map = mission.copy_source_scene_class != state[2]
        return leaves_source_scene(mission) or cross_map, mission.public_transfer or cross_map

    index = min(available, key=departure_priority)
    return pending.pop(index), denied


def independent_model(mission, allowed):
    """Pick a concrete playable model for one independent side mission.

    Args:
        mission: First task of a separate role's scenario.
        allowed: Profession and sex pairs supported by this profile.

    Returns:
        The first allowed pair in the mission's profession set.

    Raises:
        ValueError: No available character can test this offer.
    """
    professions = mission.access.professions if mission.access else ()
    candidates = [pair for pair in allowed if not professions or pair[0] in professions]
    if not candidates:
        raise ValueError(f"No eligible model for independent mission {mission.mission_id}")
    return min(candidates)


def independent_choice_roots(missions, independent):
    """Find standalone test routes requiring a second character for an alternative choice."""
    pending = [
        parent for mission in missions.values() if mission.choice is not None for parent in mission.prerequisites
    ]
    roots, visited = set(), set()
    while pending:
        parent = pending.pop()
        if parent in visited:
            continue
        visited.add(parent)
        if parent in independent:
            roots.add(parent)
        else:
            pending.extend(missions[parent].prerequisites)
    return roots


def complete_refinement(client, state, mission, web, game, walk_area):
    """Raise one earned equipment item's rank by one using its material stack.

    Use a real native request at the authored refiner. Observe the result,
    material and equipment updates and mission completion in that order. Check
    the exact persisted inventory change independently of the wire result.

    Args:
        client: Connected character with the accepted refinement objective.
        state: Current persisted role checkpoint.
        mission: Authored refinement mission.
        web: Test world containing the character and mission state.
        game: Game listener supplying its authored equipment rule and maps.
        walk_area: Checked navigation function for the current connection.

    Returns:
        Confirmed position and the item ID, GUID and rank of the refined gear.

    Raises:
        AssertionError: The role lacks the earned items or required level,
            the profile does not support a one-material step, or the native
            response or persisted state is incorrect.
    """
    account, role, _, saved, _, _ = state
    goal = mission.refine_gear
    rule = game.bag.refinement if game.bag is not None else None
    assert rule is not None and rule.npc_data_id is not None, (state, mission.mission_id, "missing refinement rule")
    assert 1 <= goal.level <= len(rule.ladder) + 1, (state, mission.mission_id, goal.level)
    step = rule if goal.level == 1 else rule.ladder[goal.level - 2]
    assert step.material_quantity == 1, (state, mission.mission_id, step.material_quantity)
    assert game.role(account, role)["level"] >= step.min_level, (state, mission.mission_id, step.min_level)
    with web.transaction() as database:
        bag = load_bag(database, role)
        equipped = load_equipment(database, role)
        ranks = {
            guid: rank
            for item_id in rule.eligible_item_ids
            for guid, rank in refinement_levels(database, role, item_id).items()
        }
        issued = mission_store.issued_item(database, role, goal.grant_mission_id) if goal.grant_mission_id else None
        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED, state
    target = next(
        (
            (pack, slot, stack)
            for pack, slots in ((EQUIPMENT_PACK, equipped), (BACKPACK, bag))
            for slot, stack in slots.items()
            if stack.item_id in goal.item_ids
            and stack.item_id in rule.eligible_item_ids
            and stack.item_id in game.bag.equipment
            and stack.bound
            and stack.quantity == 1
            and ranks.get(stack.guid, 0) == goal.level - 1
            and (goal.grant_mission_id is None or stack.guid == issued)
        ),
        None,
    )
    assert target is not None, (state, mission.mission_id, "missing earned eligible gear", goal.item_ids)
    pack, gear_slot, gear = target
    previous_rank = ranks.get(gear.guid, 0)
    material = next(((slot, stack) for slot, stack in bag.items() if stack.item_id == rule.material_id), None)
    assert material is not None, (state, mission.mission_id, "missing earned refinement material", rule.material_id)
    material_slot, stone = material
    scene = game.scenes[mission.scene_class]
    mentors = {
        quest.npc.data_id
        for quest in game.refinement_missions
        if quest.scene_class == scene.class_id and quest.npc and quest.npc == quest.turn_in_npc
    }
    trainer = mission.npc.data_id if mission.npc and mission.npc.data_id in mentors else rule.npc_data_id
    refiners = [npc for npc in scene.npcs if npc.data_id == trainer]
    assert refiners, (state, mission.mission_id, "missing refiner", scene.class_id, trainer)
    npc = min(refiners, key=lambda actor: math.dist(saved, actor.position))
    saved = walk_area(client, state, scene, saved, MissionArea(npc.position, min(0.9, rule.npc_radius)))
    assert math.dist(saved, npc.position) <= rule.npc_radius, (state, mission.mission_id, saved)
    client.send(
        REFINE_EQUIPMENT,
        integer(1, pack) + integer(2, gear.guid) + integer(3, stone.guid) + integer(7, npc.server_id),
    )
    assert wait_for(client, REFINE_RESULT) == {1: 1, 2: goal.level}, state
    updates = {}
    for _ in range(2):
        update = wait_for(client, UPDATE_ITEM)
        updates[update[1], update[2]] = dict(scalar_fields(update[3]))
    gear_update = updates[pack, gear_slot]
    assert {field: gear_update[field] for field in (1, 2, 3, 4, 14)} == {
        1: gear.item_id,
        2: gear.guid,
        3: 1,
        4: 1,
        14: goal.level,
    }, state
    material_update = updates[BACKPACK, material_slot]
    if stone.quantity == 1:
        expected = {1: 2**64 - 1, 2: 0, 3: 0, 4: 0}
        del bag[material_slot]
    else:
        expected = {1: stone.item_id, 2: stone.guid, 3: int(stone.bound), 4: stone.quantity - 1}
        bag[material_slot] = replace(stone, quantity=stone.quantity - 1)
    assert {field: material_update[field] for field in expected} == expected, state
    assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
    with web.transaction() as database:
        assert load_bag(database, role) == bag, state
        assert load_equipment(database, role) == equipped, state
        ranks[gear.guid] = goal.level
        assert {
            guid: rank
            for item_id in rule.eligible_item_ids
            for guid, rank in refinement_levels(database, role, item_id).items()
        } == ranks, state
        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.COMPLETED, state
    print(
        json.dumps(
            {
                "event": "game_mission_refinement_verified",
                "role_id": role,
                "mission_id": mission.mission_id,
                "item_id": gear.item_id,
                "item_guid": gear.guid,
                "previous_rank": previous_rank,
                "level": goal.level,
                "material_id": stone.item_id,
                "material_quantity": step.material_quantity,
                "role_level": game.role(account, role)["level"],
            }
        ),
        flush=True,
    )
    return saved, (gear.item_id, gear.guid, goal.level)


def collect_pickup_prerequisite(state, mission, web, game, clock, select_role, walk_area):
    """Complete a client-only pickup step through distinct timed interactions.

    The owning quest remains accepted if it was offered automatically, or
    unaccepted if its giver waits for all pickups. Verify the collection
    without creating a mission or granting a reward for the hidden step.
    Restore an earned receipt and refuse an unfinished interaction after a
    reconnect before continuing the collection.

    Args:
        state: Current persisted role checkpoint.
        mission: Authored mission owning the pickup prerequisite.
        web: Test world containing role and receipt storage.
        game: Game listener providing its authored scenes and role.
        clock: The existing controlled world clock.
        select_role: Context manager reconnecting at the saved checkpoint.
        walk_area: Checked navigation for the selected character.

    Returns:
        Updated checkpoint at the last confirmed pickup position.
    """
    account, role, scene_class, saved, _, _ = state
    pickup = mission.pickup_prerequisite
    expected_stage = mission_store.ACCEPTED if mission.npc is None else None
    assert scene_class == pickup.scene_class, (state, pickup.pickup_mission_id)
    scene = game.scenes[scene_class]
    objects = [(index, obj) for index, target in enumerate(pickup.targets) for obj in target.objects[: target.count]]
    collected = set()
    before = game.role(account, role)

    def balances(database):
        """Read all rewards that a pickup must leave unchanged.

        Args:
            database: Transaction containing current item, wallet and title state.

        Returns:
            Character inventory, equipped items, silver and titles.
        """
        return (
            load_bag(database, role),
            load_equipment(database, role),
            wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0)),
            tuple(load_titles(database, role)),
        )

    with web.transaction() as database:
        assert mission.prerequisite_met(database, role), state
        before_balances = balances(database)

    def verify_progress():
        """Check exact durable receipts and the unchanged owning mission stage."""
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, pickup.pickup_mission_id) is None, state
            assert mission_store.mission_stage(database, role, mission.mission_id) == expected_stage, state
            assert pickup.collected(database, role) == collected, state
            assert set(mission_store.pickup_receipts(database, role, pickup.pickup_mission_id)) == collected, state

    def verify_snapshot(client):
        """Require the visible owning quest, but no server entry for the pickup.

        Args:
            client: Acknowledged loopback connection after role selection.
        """
        entries = wait_for(client, 11306, repeated=True)
        ids = [dict(scalar_fields(entry))[1] for field, entry in entries if field == 1]
        assert pickup.pickup_mission_id not in ids, state
        assert ids.count(mission.mission_id) == int(expected_stage is not None), state
        verify_progress()

    def request(client, index, target_state):
        """Send an explicit pickup target state and confirm server processing.

        Args:
            client: Connected character performing the interaction.
            index: Mounted zero-based target index, explicitly encoded even for zero.
            target_state: Accepted for starting or completed for finishing.
        """
        client.send(
            MISSION_STATE_REQUEST,
            integer(1, pickup.pickup_mission_id) + integer(2, index) + integer(3, target_state),
        )
        client.send(1)
        assert wait_for(client, 2) == {}, state

    def walk_object(client, index, obj):
        """Reach one unambiguous object for the current target.

        Args:
            client: Connected character.
            index: Target index being collected.
            obj: Authored object selected for this distinct collection.
        """
        nonlocal saved
        saved = walk_area(client, state, scene, saved, obj.area, pickup=True)
        assert [
            candidate.object_id
            for candidate in pickup.targets[index].objects
            if candidate.object_id not in collected and scene.reaches_pickup(saved, candidate.area)
        ] == [obj.object_id], state

    def collect(client, index, obj, *, test_early=False):
        """Start and finish a timed collection using the server clock.

        Args:
            client: Connected character at the pickup object.
            index: Target index being collected.
            obj: Selected object with its authored duration.
            test_early: Check premature completion while virtual time is still frozen.
        """
        request(client, index, mission_store.ACCEPTED)
        verify_progress()
        if test_early and not clock.soak:
            request(client, index, mission_store.COMPLETED)
            verify_progress()
        clock.until(clock() + obj.seconds + 0.01)
        request(client, index, mission_store.COMPLETED)
        collected.add(obj.object_id)
        verify_progress()

    with select_role(state) as client:
        verify_snapshot(client)
        contact = mission.npc or mission.turn_in_npc
        saved = walk_area(client, state, scene, saved, contact.area)
        if mission.npc is not None:
            client.send(11257, integer(1, mission.mission_id))
            assert wait_for(client, 10482) == {2: 0}, state
        else:
            assert mission.speak, state
            (actor,) = (
                npc
                for npc in scene.npcs
                if npc.data_id == contact.data_id
                and (mission.move_recipient or npc.position[::2] == contact.area.position[::2])
            )
            client.send(
                MISSION_OPERATE_NPC, integer(1, mission.mission_id) + integer(3, 3) + integer(4, actor.server_id)
            )
            client.send(1)
            assert wait_for(client, 2) == {}, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        verify_progress()
        index, obj = objects[0]
        walk_object(client, index, obj)
        request(client, index, mission_store.COMPLETED)
        verify_progress()
        collect(client, index, obj, test_early=True)
        request(client, index, mission_store.ACCEPTED)
        clock.until(clock() + obj.seconds + 0.01)
        request(client, index, mission_store.COMPLETED)
        verify_progress()
        if len(objects) > 1:
            index, obj = objects[1]
            walk_object(client, index, obj)
            request(client, index, mission_store.ACCEPTED)
            verify_progress()

    checkpoint = (*state[:3], saved, *state[4:])
    with select_role(checkpoint) as client:
        verify_snapshot(client)
        clock.until(clock() + obj.seconds + 0.01)
        request(client, index, mission_store.COMPLETED)
        verify_progress()
        if len(objects) > 1:
            collect(client, index, obj)
            for index, obj in objects[2:]:
                walk_object(client, index, obj)
                collect(client, index, obj)
    with web.transaction() as database:
        assert pickup.met(database, role), state
        assert balances(database) == before_balances, state
    after = game.role(account, role)
    assert all(after[field] == before[field] for field in ("level", "experience", "skill_soul")), state
    return (*state[:3], saved, *state[4:])


def collect_area_prerequisite(state, mission, web, game, clock, select_role, walk_area, *, max_new=None):
    """Verify distinct client-area actions before accepting their owning mission.

    A partial run stops at its last confirmed position. A later listener reads
    durable evidence on reconnect and confirms only the remaining areas.

    Args:
        state: Current persisted role checkpoint.
        mission: Authored mission owning the client area prerequisite.
        web: Test world containing role and receipt storage.
        game: Listener providing the scene and role snapshot.
        clock: Shared controlled world clock for timed actions.
        select_role: Context manager reconnecting at the saved checkpoint.
        walk_area: Checked navigation for the selected character.
        max_new: Optional maximum new receipts to collect before a restart.

    Returns:
        Updated checkpoint at the last confirmed area position.
    """
    account, role, scene_class, saved, _, _ = state
    prerequisite = mission.area_prerequisite
    assert scene_class == prerequisite.scene_class, state
    scene = game.scenes[scene_class]
    definition = mission.area_definition()
    before = game.role(account, role)

    def holdings(database):
        """Read all balances the client-only step must leave unchanged."""
        return (
            load_bag(database, role),
            load_equipment(database, role),
            wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0)),
            tuple(load_titles(database, role)),
        )

    with web.transaction() as database:
        assert mission.prerequisite_met(database, role), state
        collected = mission_store.area_receipts(database, role, prerequisite.area_mission_id)
        assert all(0 <= index < len(prerequisite.areas) and value == definition for index, value in collected.items())
        before_holdings = holdings(database)

    def verify_progress():
        """Check exact evidence without awarding or creating either mission."""
        with web.transaction() as database:
            assert mission_store.area_receipts(database, role, prerequisite.area_mission_id) == collected, state
            assert mission_store.mission_stage(database, role, prerequisite.area_mission_id) is None, state
            assert mission_store.mission_stage(database, role, mission.mission_id) is None, state
            assert mission.area_met(database, role) == (len(collected) == len(prerequisite.areas)), state
            assert holdings(database) == before_holdings, state
        after = game.role(account, role)
        assert all(after[field] == before[field] for field in ("level", "experience", "skill_soul")), state

    def request(client, index, target_state=mission_store.COMPLETED):
        """Send an explicit area start or completion and await server processing."""
        client.send(
            MISSION_STATE_REQUEST,
            integer(1, prerequisite.area_mission_id) + integer(2, index) + integer(3, target_state),
        )
        client.send(1)
        assert wait_for(client, 2) == {}, state

    with select_role(state) as client:
        entries = wait_for(client, 11306, repeated=True)
        ids = {dict(scalar_fields(entry))[1] for field, entry in entries if field == 1}
        assert not ids.intersection({prerequisite.area_mission_id, mission.mission_id}), state
        verify_progress()
        for index in collected:
            if scene.reaches_objective(saved, prerequisite.areas[index], inclusive=False):
                request(client, index)
                verify_progress()
        remaining = [index for index in range(len(prerequisite.areas)) if index not in collected]
        if remaining:
            if not mission.remote_arrival_report:
                saved = walk_area(client, state, scene, saved, mission.npc.area)
            client.send(11257, integer(1, mission.mission_id))
            assert wait_for(client, 10482) == {2: 0}, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
            verify_progress()
        for index in remaining[:max_new]:
            area = prerequisite.areas[index]
            saved = walk_area(client, state, scene, saved, area)
            verify_progress()
            if area.seconds:
                request(client, index)
                verify_progress()
                request(client, index, mission_store.ACCEPTED)
                if not clock.soak:
                    request(client, index)
                    verify_progress()
                clock.until(clock() + area.seconds + 0.01)
            request(client, index)
            collected[index] = definition
            verify_progress()
            request(client, index)
            verify_progress()
    return (*state[:3], saved, *state[4:])


def entry_updates(client, command):
    """Read matching entry updates under one deadline.

    Args:
        client: Connected loopback client.
        command: Required update number.

    Yields:
        Scalar fields of each matching update.
    """
    for opcode, payload in pending_packets(client, command):
        assert opcode != 11370, "Unexpected introduction"
        assert opcode != 10049, "Server corrected a validated walking step"
        if opcode == command:
            yield scalar_fields(payload)


def descend(client, role, serial, start, end):
    """Exercise a configured descent with synthetic movement on the live test connection.

    Args:
        client: Connected loopback client controlling the character.
        role: Character expected in the jump confirmations.
        serial: Movement sequence assigned by the portal.
        start: Last confirmed position within the departure zone.
        end: Grounded landing point of the configured jump.
    """
    steps = max(6, math.ceil(math.dist(start, end) / 1.1))
    phases = [(1, 1), (1, 2), (2, 1), (3, 1), (3, 2)] + [(3, 3)] * (steps - 6) + [(3, 4), (3, 5), (0, 0)]
    previous = start
    for index, (jump, section) in enumerate(phases):
        fraction = min(index / steps, 1)
        x, y, z = (a + fraction * (b - a) for a, b in zip(start, end, strict=True))
        point = x, y + 4 * fraction * (1 - fraction), z
        delta = tuple(b - a for a, b in zip(previous, point, strict=True))
        if index:
            sleep(0.125)
        client.send(
            12027,
            integer(1, jump)
            + position(point, 2)
            + position((1 + index / 8,), 5)
            + integer(6, section)
            + position((*delta, 0.125 if index else 0), 7),
        )
        ack = next(values for fields in entry_updates(client, 11101) if (values := dict(fields))[1] == role)
        assert (ack[2], ack[7]) == (jump, section)
        previous = point
    client.send(13032, position(end) + integer(4, 1) + integer(6, serial))
    client.send(1)
    wait_for(client, 2)


def check_vitals(client, role, stats):
    """Validate the first health or mana snapshot after partial role updates.

    Args:
        client: Connected loopback client.
        role: Expected role ID.
        stats: Configured maximum and initial values.
    """
    for fields in entry_updates(client, 12432):
        attributes = dict(fields)
        assert attributes[1] == role
        if {2, 3, 5, 6}.intersection(attributes):
            assert attributes[2] == stats.get("hp", stats["max_hp"]), role
            assert attributes[5] == stats["max_hp"], role
            assert attributes[3] == stats.get("mp", stats["max_mp"]), role
            assert attributes[6] == stats["max_mp"], role
            return


def wait_for(client, command, *, repeated=False):
    """Read through background updates while checking movement and entry.

    Args:
        client: Connected loopback client for the selected character.
        command: Expected server command.
        repeated: Preserve ordered fields for collections with repeated entries.

    Returns:
        The decoded field list or mapping for the expected command.

    Raises:
        AssertionError: The connection closes or a correction or repeated intro arrives.
        TimeoutError: Background traffic outlasts the response budget.
    """
    fields = next(entry_updates(client, command))
    return list(fields) if repeated else dict(fields)


def finish_connection(client):
    """Complete queued test responses before closing a successful TCP session.

    A final heartbeat confirms pending requests have been handled. Shut down
    the write side, then read the remaining responses until the server closes
    its side. Keep a single drain deadline and propagate any transport error.

    Args:
        client: Connected loopback acceptance client.

    Raises:
        AssertionError: A movement correction or repeated introduction arrived.
        TimeoutError: The final heartbeat or orderly shutdown missed the deadline.
        OSError: The underlying connection failed.
    """
    client.send(1)
    assert wait_for(client, 2) == {}
    client.socket.shutdown(socket.SHUT_WR)
    deadline = monotonic() + 10
    timeout = client.socket.gettimeout()
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out draining the acceptance connection")
        client.socket.settimeout(remaining if timeout is None else min(timeout, remaining))
        packet = client.receive()
        if monotonic() >= deadline:
            raise TimeoutError("Timed out draining the acceptance connection")
        if packet is None:
            return
        opcode, _ = packet
        assert opcode != 11370, "Unexpected introduction"
        assert opcode != 10049, "Server corrected a validated walking step"


@contextmanager
def acceptance_connection(case, game, ticket):
    """Close a successful acceptance connection after its pending responses.

    Args:
        case: Loopback test fixture.
        game: Local game listener.
        ticket: Ticket issued by the isolated world.

    Yields:
        The connected test client. A failure inside the test propagates directly.
    """
    with case.connect(game, ticket) as client:
        yield client
        finish_connection(client)


def check_reach_after_walk(client, mission, web, role):
    """Check completion of a reached objective.

    Args:
        client: Connected loopback client.
        mission: Authored movement or interaction objective.
        web: Test world containing the role.
        role: Character following the objective.
    """
    if mission.requires_interaction:
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
        client.send(MISSION_STATE_REQUEST, mission_target_state(mission.mission_id, 2))
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}
    with web.transaction() as database:
        expected = mission_store.TURNED_IN if mission.turn_in_on_interaction else mission_store.COMPLETED
        assert mission_store.mission_stage(database, role, mission.mission_id) == expected


def finish_public_report(client, state, mission, scene, saved, walk_area, turn_in):
    """Walk to an ordinary quest contact and submit its report once.

    Args:
        client: Connected character submitting the report.
        state: Saved role checkpoint.
        mission: Completed mission awaiting a report.
        scene: Public mission scene.
        saved: Current confirmed position.
        walk_area: Callback that moves the role to a report area.
        turn_in: Callback requiring a successful commit and a refused duplicate.

    Returns:
        Confirmed position after reporting.
    """
    if not (mission.read_message or mission.personal_level_report):
        saved = walk_area(client, state, scene, saved, mission.turn_in_npc.area)
    turn_in(client, mission.mission_id, state[5])
    return saved


def enter_cross_map_portal(client, state, mission, web, game, walk_area, copy_assignment, holdings, before, balance):
    """Walk to a public portal, confirm its map assignment, and preserve the active mission.

    Args:
        client: Connected character in the portal source map.
        state: Current persisted role checkpoint.
        mission: Accepted cross-map movement and report objective.
        web: Test world containing mission state.
        game: Active listener providing registered maps.
        walk_area: Checked movement to the configured portal entrance.
        copy_assignment: Verify ordinary scene assignment and acknowledgment.
        holdings: Read the balances affected by the mission reward.
        before: Role attributes recorded before the objective.
        balance: Reward balances recorded before the objective.

    Returns:
        Checkpoint in the destination map with the same preceding mission.
    """
    account, role, current, saved, parent, key = state
    source, destination = game.scenes[current], game.scenes[mission.scene_class]
    (portal,) = (
        portal
        for portal in source.mission_portals
        if portal.mission_id == mission.mission_id
        and getattr(portal, "destination_scene", None) == destination.class_id
    )
    assert not mission.action.contains(portal.destination), (state, portal)
    walk_area(client, state, source, saved, portal.entrance)
    client.send(11800, integer(1, portal.portal_id))
    saved = copy_assignment(client, state, destination, portal.destination)
    assert not mission.action.contains(saved), (state, saved)
    client.send(12895, integer(1, mission.mission_id))
    assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
    persisted = game.role(account, role)
    assert (persisted["scene_class"], persisted["scene_instance"]) == (destination.class_id, destination.instance), (
        state
    )
    assert math.dist(tuple(persisted[axis] for axis in "xyz"), saved) < 0.001, state
    assert all(persisted[field] == before[field] for field in ("experience", "level", "skill_soul")), state
    assert holdings(role, mission) == balance, state
    with web.transaction() as database:
        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED, state
    return account, role, destination.class_id, saved, parent, key


def walk_to_guide(client, scene, mission):
    """Follow both starter objectives and check progress during the walk.

    Parallel new characters can otherwise enqueue the entire trip before the
    first delivery request. Its timeout would include every outstanding move.

    Args:
        client: Connected starter role.
        scene: Loaded starting map with a surface model.
        mission: First objective and its report contact.

    Returns:
        Last point sent to the server.

    Raises:
        AssertionError: A step is invalid or the server corrects the walk.
        TimeoutError: A movement window is not acknowledged in time.
    """
    paced = soak_enabled()
    pending = 0
    last = scene.spawn
    for target in (mission.action.position, mission.turn_in_npc.area.position):
        start = last
        steps = math.ceil(math.dist(start, target) / 0.29)
        for step in range(1, steps + 1):
            x, y, z = (a + (b - a) * step / steps for a, b in zip(start, target, strict=True))
            heights = scene.ground.surfaces_at(x, z)
            point = (x, min(heights, key=lambda height: abs(height - y)), z)
            assert scene.accepts_move(last, point), (scene.class_id, last, point)
            if paced:
                sleep(0.1)
            client.send(13032, position(point))
            last = point
            pending += 1
            if pending == WALK_WINDOW:
                client.send(1)
                wait_for(client, 2)
                pending = 0
    return last


@pytest.mark.parametrize("interrupt", [False, True], ids=["direct", "restart_at_guide"])
def test_starter_routes_after_restart(tmp_path, interrupt, monkeypatch):
    """Check both models per profession, turn in once and resume on one persistent database.

    Args:
        tmp_path: Private directory for the acceptance database.
        interrupt: Restart before turn-in instead of testing extra reconnect rounds.
        monkeypatch: Isolate combat time from transport and quest deadlines.
    """
    clock = AcceptanceClock()
    combat_clock = AcceptanceClock()
    if not clock.soak:
        monkeypatch.setattr("pwm.game.global_game.time_ns", lambda: int(combat_clock() * 1_000_000_000))
    rounds = int(os.environ.get("PWM_ACCEPTANCE_RECONNECT_ROUNDS", "0"))
    interval = int(os.environ.get("PWM_ACCEPTANCE_RECONNECT_SECONDS", "180"))
    if rounds < 0 or interval <= 0:
        pytest.fail("Use non-negative reconnect rounds and a positive interval in seconds")
    profile = load_profile()
    files, args, primary, options = profile
    assert not acceptance_gaps(primary, options, economy=files.model.economy, loot=files.model.loot)
    scenes = {job: scene for scene in (primary, *options["extra_scenes"]) for job in scene.start_professions}
    assert sorted(scenes) == list(range(15))
    assert len({scene.class_id for scene in scenes.values()}) == 4
    missions = parse_missions(options["quest"])
    portal_sources = continuation_portal_sources((primary, *options["extra_scenes"]))
    models = [(job, sex) for job in scenes for sex in (0, 1)]
    allowed = options.get("creation_models", set(models))
    assert {job for job, _ in allowed} == set(scenes)
    accounts = {f"role{job}x{sex}": f"local-role-acceptance-profile-{job}-{sex}-synthetic" for job, sex in models}
    natural_receipts = {account: [] for account in accounts}
    selected_rules = {}
    if interrupt and args.game_mission_rules:
        rules = read_mission_rules(args.game_mission_rules)
        rows = read_mission_server_rows(args.game_profession_cdn_root)
        selected_rules = select_mission_rules(rows, rules)
    independent = [key for key, rule in selected_rules.items() if rule.open_at_npc or rule.open_at_delivery]
    accounts.update({f"offer{key}": f"local-independent-offer-{key}-synthetic" for key in independent})
    choice_roots = independent_choice_roots(missions, independent)
    accounts.update({f"offer{key}right": f"local-independent-offer-{key}-right-synthetic" for key in choice_roots})
    choice_selections = {}
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "starts.sqlite3"
    starter_holdings = {}
    refined_items = {}

    serve = partial(serve_profile, profile, case.database, accounts, clock=clock)

    def create_and_walk(model):
        """Verify the initial model, area, intro and the first mission on the same connection."""
        job, sex = model
        account = f"role{job}x{sex}"
        key = f"{job}:{sex}"
        scene = scenes[job]
        (mission,) = (m for m in missions.values() if job in m.start_professions)
        with acceptance_connection(case, game, case.ticket(web, accounts[account])[1]) as client:
            case.take(client, 10003)
            name = f"Trial{chr(65 + job)}{chr(65 + sex)}"
            if model not in allowed:
                client.send(10004, text(1, name) + integer(2, sex) + integer(3, job))
                assert case.take(client, 10005)[1] == 1
                return None
            role = case.create(client, name, profession=job, sex=sex)
            case.assert_mission_entry(case.take(client, 10482)[1], mission.mission_id, 1)
            case.take(client, 11827)
            config = case.take(client, 12035)
            assert config.get(801) == config.get(803) == 1
            if options.get("practice"):
                assert wait_for(client, 11515) == {}
            packet = wait_for(client, 10954)
            assert packet[1] == scene.class_id and math.dist(coordinates(packet), scene.spawn) < 0.001
            player = case.take(client, 12507)
            assert dict(scalar_fields(player[1]))[2] == scene.player_data_ids[key]
            assert case.take(client, 11370)[1] == scene.intro_cutscene
            client.send(10276, integer(1, 1))
            client.send(11841, integer(1, scene.intro_cutscene))
            wardrobe = wait_for(client, 10431, repeated=True)
            assert wardrobe == [(2, 2**64 - 1)] * 9 + [(3, 0)] * 9, key
            check_vitals(client, role, options["starting_stats"][key])
            point = walk_to_guide(client, scene, mission)
            if interrupt:
                client.send(1)
                wait_for(client, 2)
            else:
                check_starter_reward(client, mission, account, role, key)
            record = game.role(account, role)
            assert record["max_hp"] == options["starting_stats"][key]["max_hp"]
            saved = tuple(record[k] for k in "xyz")
            assert math.dist(saved, point) < 0.001, key
            return account, role, scene.class_id, saved, mission.mission_id, key

    def turn_in(client, mission_id, key):
        """Require one success and one refusal for the same mission.

        Args:
            client: Connected character at the receiver.
            mission_id: Mission being delivered.
            key: Character key for diagnostics.
        """
        mission = missions[mission_id]
        follow_up = mission.auto_accept_next
        for success in (1, 0):
            client.send(12895, integer(1, mission_id))
            if success and mission.pay_silver is not None:
                assert wait_for(client, MISSION_STATE) == {1: mission_id, 2: 0, 3: 2}, key
            if success and follow_up is not None:
                accepted = wait_for(client, 10482)
                assert accepted[2] == 1, (key, follow_up)
                case.assert_mission_entry(accepted[1], follow_up, 1)
                if missions[follow_up].complete_on_accept:
                    for stage in (1, 2):
                        assert wait_for(client, MISSION_STATE) == {1: follow_up, 2: 0, 3: stage}, key
                elif missions[follow_up].pay_silver is not None or missions[follow_up].reach_level is not None:
                    assert wait_for(client, MISSION_STATE) == {1: follow_up, 2: 0, 3: 1}, key
            assert wait_for(client, 12550) == {1: mission_id, 2: success}, key

    def coordinates(packet):
        """Read the scene assignment in XYZ order."""
        return tuple(struct.unpack("<f", packet[i])[0] for i in (6, 7, 8))

    def check_copy_opening(client, copy):
        """Require the authored first event before acknowledging scene arrival."""
        if copy is not None and copy.announce_first_event_on_assignment:
            opcode, payload = copy.events[0].start
            assert case.take(client, opcode) == dict(scalar_fields(payload))

    @contextmanager
    def select_role(state, *, copy=None):
        """Reconnect at the saved guide position without another introduction.

        Args:
            state: Persisted account, role, scene, position, starter and model.
            copy: Expected scripted copy opening after restoring a pending event.

        Yields:
            Connected client after the first attribute update.
        """
        account, role, expected, saved, _, _ = state
        with acceptance_connection(case, game, case.ticket(web, accounts[account])[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            packet = wait_for(client, 10954)
            assert packet[1] == expected and math.dist(coordinates(packet), saved) < 0.001, account
            if game.scenes[expected].arrival_only:
                assert packet[2] == role, state
            if copy is not None and copy.announce_first_event_on_assignment:
                player = wait_for(client, 12507)
                assert player[3] == expected and player[4] == role, state
                check_copy_opening(client, copy)
            client.send(10276, integer(1, 1))
            check_vitals(client, role, game.role(account, role))
            yield client

    def check_saved_mission(client, mission_id, status):
        """Require one entry in the resumed mission list with the expected progress."""
        entries = wait_for(client, 11306, repeated=True)
        matches = [entry for field, entry in entries if field == 1 and dict(scalar_fields(entry))[1] == mission_id]
        assert len(matches) == 1, mission_id
        case.assert_mission_entry(matches[0], mission_id, status)

    def check_experience(before, after, mission):
        """Account for the XP retained and spent on automatic levels after one turn-in.

        Args:
            before: Starting attributes or the role before the objective.
            after: Persisted role after delivery.
            mission: Mission providing the expected award.
        """
        level = before.get("level", 1)
        experience = before.get("experience", 0) + mission.experience
        auto = game.automatic_progression
        if auto is not None:
            rules = auto.rules.get(after["profession"], {})
            while level < game.level_limits.max_auto_level and level in rules and experience >= rules[level][0]:
                experience -= rules[level][0]
                level += 1
        assert (after["level"], after["experience"]) == (level, experience), (mission.mission_id, after["id"])

    def reconnect(state, *, at_guide=False):
        """Require the saved position and reject duplicate quest rewards after restart."""
        account, role, _, _, mission_id, key = state
        mission = missions[mission_id]
        with select_role(state) as client:
            if at_guide:
                check_saved_mission(client, mission_id, 2)
                check_starter_reward(client, mission, account, role, key)
            else:
                assert (game.role(account, role)["skill_soul"], holdings(role, mission)) == starter_holdings[account]
                client.send(12895, integer(1, mission_id))
                assert wait_for(client, 12550) == {1: mission_id, 2: 0}
            assert (game.role(account, role)["skill_soul"], holdings(role, mission)) == starter_holdings[account]
            check_experience(options["starting_stats"][key], game.role(account, role), mission)

    def accept_delivery(pair):
        """Accept a continuation through the guide dialogue before shutting down."""
        state, mission = pair
        with select_role(state) as client:
            client.send(11257, integer(1, mission.mission_id))
            accepted = wait_for(client, 10482)
            assert accepted[2] == 1, state
            case.assert_mission_entry(accepted[1], mission.mission_id, 1)

    def holdings(role, mission):
        """Read the balances affected by the configured reward in one snapshot."""
        items = Counter()
        with web.transaction() as database:
            silver = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
            if mission.start_professions or mission.items or mission.profession_items or mission.refine_gear:
                for stack in load_bag(database, role).values():
                    items[stack.item_id] += stack.quantity
            titles = {title for title, _ in load_titles(database, role)} if mission.title_id else set()
        return silver, items, titles

    def check_reward(state, mission, before, balance):
        """Compare a delivered reward with balances held before the objective.

        Args:
            state: Persisted account and role checkpoint.
            mission: Authored objective with its reward and optional silver fee.
            before: Role attributes before delivery.
            balance: Silver, item and title balances before delivery.

        Returns:
            Persisted character attributes after the confirmed delivery.
        """
        account, role, *_ = state
        silver, items, titles = balance
        persisted = game.role(account, role)
        check_experience(before, persisted, mission)
        assert (persisted["skill_soul"] or 0) == (before["skill_soul"] or 0) + mission.skill_soul, state
        if mission.refine_gear is not None:
            items[game.bag.refinement.material_id] -= 1
        for item, amount in mission.items:
            items[item] += amount
        if mission.profession_items:
            items[mission.profession_items[str(before["profession"])]] += 1
        if mission.title_id is not None:
            titles.add(mission.title_id)
        assert holdings(role, mission) == (silver + mission.silver - (mission.pay_silver or 0), items, titles), state
        if account in natural_receipts:
            with web.transaction() as database:
                natural_receipts[account].append(reward_receipt(database, role, mission, before, persisted))
        return persisted

    def check_starter_reward(client, mission, account, role, key):
        """Verify the first reward and retain its expected holdings for reconnects.

        Args:
            client: Connected character at the starter delivery.
            mission: Completed starter objective.
            account: Account owning the character.
            role: Stored character ID.
            key: Profession and gender key for diagnostics.
        """
        before = game.role(account, role)
        balance = holdings(role, mission)
        turn_in(client, mission.mission_id, key)
        persisted = check_reward((account, role, key), mission, before, balance)
        starter_holdings[account] = persisted["skill_soul"], holdings(role, mission)

    def complete_delivery(pair):
        """Resume a delivery and check the effect of a second turn-in.

        Args:
            pair: Saved state and the accepted delivery.

        Returns:
            Updated role state for the next eligible guide.
        """
        state, mission = pair
        account, role, _, saved, _, key = state
        with select_role(state) as client:
            check_saved_mission(client, mission.mission_id, 1)
            before = game.role(account, role)
            balance = holdings(role, mission)
            scene = game.scenes[mission.scene_class]
            x, _, z = mission.action.position
            step = next(
                point
                for dx, dz in ((0.1, 0), (-0.1, 0), (0, 0.1), (0, -0.1))
                for height in scene.ground.surfaces_at(x + dx, z + dz)
                if math.dist(saved, point := (x + dx, height, z + dz)) > 0.01
                and scene.accepts_move(saved, point)
                and scene.reaches_objective(point, mission.action)
            )
            client.send(13032, position(step))
            assert wait_for(client, 11827) == {1: mission.mission_id, 2: 0, 3: 2}, state
            turn_in(client, mission.mission_id, key)
            persisted = check_reward(state, mission, before, balance)
            return account, role, state[2], tuple(persisted[k] for k in "xyz"), state[4], key

    routes = {}
    route_lock = Lock()

    def walk_area(client, state, scene, start, area, *, require_step=False, on_arrival=None, pickup=False):
        """Share path planning across roles in this fixed profile and verify each walk independently."""
        account, role, *_ = state
        last = start
        contact = scene.reaches_pickup if pickup else scene.reaches_objective
        key = scene.class_id, tuple(start), tuple(area.position), area.radius, require_step, pickup
        with route_lock:
            if key not in routes:
                routes[key] = route_to(scene, start, area, require_step=require_step, pickup=pickup, cooperative=True)
            path = routes[key]
        for index, point in enumerate(path, 1):
            if point == last:
                continue
            if clock.soak:
                sleep(math.dist(last, point) / (scene.move_speed or 3.6) + 0.04)
            client.send(13032, position(point))
            last = point
            if on_arrival is not None and contact(point, area, inclusive=False):
                on_arrival()
                on_arrival = None
            if index % WALK_WINDOW == 0:
                client.send(1)
                wait_for(client, 2)
        assert on_arrival is None, (state, area, last)
        client.send(1)
        wait_for(client, 2)
        saved = tuple(game.role(account, role)[k] for k in "xyz")
        assert math.dist(saved, last) < 0.001, (state, scene.class_id, last, saved)
        assert contact(saved, area, inclusive=False), (state, area, saved)
        return saved

    def accept_continuation(pair):
        """Accept a continuation or check a saved automatic acceptance.

        An ordinary transfer quest has a giver in its previous private scene and
        an objective in the destination map. Confirm the new assignment and
        acknowledge it before saving the checkpoint for delivery after restart.

        Args:
            pair: Persisted checkpoint and eligible continuation.

        Returns:
            New checkpoint with the current scene and confirmed saved position.
        """
        state, mission = pair
        scene = game.scenes[state[2]]
        account, role, *_ = state
        saved = state[3]
        assigned = scene.class_id
        assert assigned == mission.copy_source_scene_class or assigned in portal_sources.get(mission.mission_id, ()), (
            state,
            mission.mission_id,
        )
        with select_role(state) as client:
            automatically_accepted = False
            if mission.prerequisites:
                with web.transaction() as database:
                    assert mission.prerequisite_met(database, role), (state, mission.mission_id)
                    automatically_accepted = (
                        any(missions[parent].auto_accept_next == mission.mission_id for parent in mission.prerequisites)
                        and mission_store.mission_stage(database, role, mission.mission_id) is not None
                    )
                    if mission.area_prerequisite is not None:
                        assert mission.area_met(database, role), state
                        assert (
                            mission_store.mission_stage(database, role, mission.area_prerequisite.area_mission_id)
                            is None
                        ), state
                    if mission.pickup_prerequisite is not None:
                        assert mission.pickup_met(database, role), state
                        assert (
                            mission_store.mission_stage(database, role, mission.pickup_prerequisite.pickup_mission_id)
                            is None
                        ), state
            else:
                assert state[4] is None and mission.mission_id in independent
            if mission.npc is not None and not automatically_accepted:
                saved = walk_area(client, state, scene, saved, mission.npc.area)
            before, balance = game.role(account, role), holdings(role, mission)
            if automatically_accepted or (
                mission.npc is None and mission.client_accept is None and not mission.accept_in_arrival
            ):
                assert mission.prerequisites and all(
                    missions[parent].auto_accept_next == mission.mission_id or mission.choice_prerequisite == parent
                    for parent in mission.prerequisites
                )
                if mission.choice_prerequisite is not None:
                    parent = mission.choice_prerequisite
                    with web.transaction() as database:
                        assert mission_store.selected_successor(database, role, parent) == mission.mission_id, state
                        (other,) = set(missions[parent].choice) - {mission.mission_id}
                        assert mission_store.mission_stage(database, role, other) is None, state
                ready = mission.complete_on_accept or (
                    mission.reach_level is not None and before["level"] >= mission.reach_level
                )
                stage = mission_store.COMPLETED if ready else mission_store.ACCEPTED
                check_saved_mission(client, mission.mission_id, stage)
                if mission.npc is not None:
                    saved = walk_area(client, state, scene, saved, mission.npc.area)
                client.send(11257, integer(1, mission.mission_id))
                assert wait_for(client, 10482) == {2: 0}, state
                client.send(MISSION_ABANDON, integer(1, mission.mission_id))
                assert wait_for(client, MISSION_ABANDON_RESULT) == {1: mission.mission_id, 2: 0}, state
                with web.transaction() as database:
                    assert mission_store.mission_stage(database, role, mission.mission_id) == stage, state
            else:
                client.send(11257, integer(1, mission.mission_id))
                accepted = wait_for(client, 10482)
                assert accepted[2] == 1, (state, mission.mission_id)
                immediate_copy = mission.copy_scene and mission.copy_scene.enter_on_accept
                case.assert_mission_entry(
                    accepted[1],
                    mission.mission_id,
                    3 if mission.arrival_scene or mission.copy_scene and not immediate_copy else 1,
                )
                if mission.complete_on_accept:
                    for stage in (1, 2):
                        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: stage}, state
                elif mission.countdown_seconds:
                    client.send(12895, integer(1, mission.mission_id))
                    assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
                elif mission.reach_level is not None or mission.pay_silver is not None:
                    assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 1}, state
                    if mission.reach_level is not None and before["level"] >= mission.reach_level:
                        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
                elif immediate_copy:
                    destination = game.scenes[mission.copy_scene.scene_class]
                    saved = copy_assignment(client, state, destination, destination.spawn, opening=mission.copy_scene)
                    assigned = destination.class_id
                elif mission.transfers_on_accept:
                    if mission.transfer_profession is not None:
                        assert before["profession"] == mission.transfer_profession, (state, mission.mission_id)
                    assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 1}, state
                    destination = game.scenes[mission.scene_class]
                    assert not destination.arrival_only, state
                    saved = copy_assignment(client, state, destination, destination.spawn)
                    assigned = destination.class_id
                    with web.transaction() as database:
                        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
            assert game.role(account, role)["experience"] == before["experience"], state
            assert holdings(role, mission) == balance, state
        return account, role, assigned, saved, state[4], state[5]

    def fight_actor(client, state, attack, actor, target, *, timed_victory=False):
        """Use ordinary attacks until one private opponent reaches zero health."""
        _, role, *_ = state
        hp = target.hp
        while hp:
            client.send(USE_SKILL, integer(1, attack.skill_id) + integer(2, actor.server_id))
            hp = max(0, hp - attack.effect.damage)
            if timed_victory and hp == 0:
                packets = {opcode: dict(scalar_fields(body)) for opcode, body in script_heartbeat(client)}
                assert packets[TARGET_HP] == {1: actor.server_id, 2: 0}, state
                assert packets[SKILL_FINISH] == {1: role, 2: 2, 3: attack.skill_id}, state
                return packets
            assert wait_for(client, TARGET_HP) == {1: actor.server_id, 2: hp}, state
            assert wait_for(client, SKILL_FINISH) == {1: role, 2: 2, 3: attack.skill_id}, state
            combat_clock.until(combat_clock() + attack.effect.cooldown_ms / 1000 + 0.05)

    def defeat_targets(client, state, mission, scene, point):
        """Fight each private opponent and verify the incremental quest counter."""
        _, role, *_ = state
        profession = int(state[5].split(":")[0])
        attack = game.attacks[profession]
        count = 0
        for actor in scene.npcs:
            target = game.combat_targets.get((scene.class_id, actor.server_id))
            if (
                target is None
                or actor.data_id != mission.loot.npc_data_id
                or target.requires_mission != mission.mission_id
            ):
                continue
            point = walk_area(client, state, scene, point, MissionArea(actor.position, min(0.9, attack.effect.radius)))
            fight_actor(client, state, attack, actor, target)
            count = min(mission.loot.count, count + mission.loot.per_defeat)
            assert wait_for(client, MISSION_PARAM) == {1: mission.mission_id, 2: 0, 3: 0, 4: count}, state
            if count == mission.loot.count:
                assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
                if mission.turn_in_on_defeat:
                    assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
            for _ in range(3):
                client.send(USE_SKILL, integer(1, attack.skill_id) + integer(2, actor.server_id))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                states = {key: (stage, value) for key, stage, value in mission_store.snapshot(database, role)}
                stage = 3 if mission.turn_in_on_defeat else 2
                assert states[mission.mission_id] == (stage if count == mission.loot.count else 1, count), state
            if count == mission.loot.count:
                break
        assert count == mission.loot.count, (state, mission.mission_id, count)
        return point

    def copy_assignment(client, state, scene, expected, *, opening=None):
        """Confirm a scene assignment, acknowledgment and saved ground position.

        Args:
            client: Connected character receiving the assignment.
            state: Persisted account and role checkpoint.
            scene: Expected destination scene.
            expected: Authored destination position.
            opening: Optional scripted copy opening.

        Returns:
            Position sent by the server, including any authored opening mount.
        """
        account, role, *_ = state
        assignment = wait_for(client, 10954)
        assert (assignment[1], assignment[2], assignment[5]) == (scene.class_id, scene.instance, role), state
        point = coordinates(assignment)
        assert math.dist(point, expected) < 0.001, (state, point, expected)
        player = wait_for(client, 12507)
        assert (player[2], player[3], player[4]) == (scene.instance, scene.class_id, role), state
        check_copy_opening(client, opening)
        if opening is not None and opening.transient_mount is not None:
            ride = wait_for(client, 12856)
            assert ride[1] == role, state
            point = tuple(struct.unpack("<f", ride[i])[0] for i in (2, 3, 4))
            expected = opening.transient_mount.position
            assert math.dist(point, expected) < 0.001, (state, point, expected)
        client.send(10276, integer(1, 1))
        persisted = game.role(account, role)
        check_vitals(client, role, persisted)
        assert (persisted["scene_class"], persisted["scene_instance"]) == (scene.class_id, scene.instance), state
        assert math.dist(tuple(persisted[k] for k in "xyz"), expected) < 0.001, state
        return point

    def enter_copy(client, state, mission, destination):
        """Request a delayed copy entrance and verify its checked assignment."""
        client.send(MISSION_SPECIAL_OPERATE, integer(1, mission.mission_id))
        if not mission.copy_scene.events:
            assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 1}, state
        point = copy_assignment(client, state, destination, destination.spawn, opening=mission.copy_scene)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, state[1], mission.mission_id) == mission_store.ACCEPTED, state
        return point

    def defeat_copy_targets(client, state, mission, source):
        """Check the assignment on early exit, retry and win the private battle.

        A shared scene may host trials with distinct return points. The active
        trial takes precedence over the generic exit before any combat starts.

        Args:
            client: Connected character performing the trial.
            state: Persisted account and role checkpoint.
            mission: Active defeat trial in the personal room.
            source: Public scene where the character accepted the trial.

        Returns:
            Return position and any outstanding timed victory deadline.
        """
        _, role, *_ = state
        copy = mission.copy_scene
        destination = game.scenes[copy.scene_class]
        enter_copy(client, state, mission, destination)
        client.send(LEAVE_COPY_SCENE)
        for _ in range(2):
            assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 3}, state
        return_position = (
            copy.return_position
            or game.copy_leave_positions.get(destination.class_id, destination.exit_position)
            or source.spawn
        )
        point = copy_assignment(client, state, source, return_position)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
        if mission.npc is not None:
            walk_area(client, state, source, point, mission.npc.area)
        point = enter_copy(client, state, mission, destination)
        return complete_copy_battle(client, state, mission, source, point)

    def complete_copy_battle(client, state, mission, source, point):
        """Fight the authored actors and settle the ordinary or timed victory return."""
        _, role, *_ = state
        copy = mission.copy_scene
        destination = game.scenes[copy.scene_class]
        attack = game.attacks[int(state[5].split(":")[0])]
        actors = {actor.server_id: actor for actor in destination.npcs}
        hidden = next(
            (
                target_id
                for target_id in copy.defeat_targets
                if game.combat_targets[destination.class_id, target_id].requires_defeated
            ),
            None,
        )
        if hidden is not None:
            target = game.combat_targets[destination.class_id, hidden]
            point = walk_area(
                client, state, destination, point, MissionArea(actors[hidden].position, min(0.9, attack.effect.radius))
            )
            client.send(USE_SKILL, integer(1, attack.skill_id) + integer(2, hidden))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as database:
                health = combat_store.load_target_health(database, role, destination)
                assert health.get(hidden, target.hp) == target.hp, state
        for target_id in copy.defeat_targets:
            actor = actors[target_id]
            target = game.combat_targets[destination.class_id, target_id]
            point = walk_area(
                client, state, destination, point, MissionArea(actor.position, min(0.9, attack.effect.radius))
            )
            timed = copy.victory_exit_seconds is not None and target_id == copy.defeat_targets[-1]
            started_ms = int(clock() * 1000)
            victory = fight_actor(client, state, attack, actor, target, timed_victory=timed)
        if copy.victory_exit_seconds is not None:
            received_ms = int(clock() * 1000)
            assert 10954 not in victory, state
            with web.transaction() as database:
                deadline = mission_store.result_until(database, role, mission.mission_id)
                assert (
                    deadline is not None
                    and mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
                ), state
            duration_ms = copy.victory_exit_seconds * 1000
            assert started_ms <= deadline - duration_ms <= received_ms, state
            remaining = victory[11977][11]
            assert victory[11977] == {1: 1, 2: destination.class_id, 11: remaining}, state
            assert max(0, deadline - received_ms) <= remaining <= duration_ms, state
            assert victory[11461] == {1: deadline // 1000}, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
            return copy.return_position, deadline
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
        return_position = copy.return_position or game.copy_leave_positions.get(destination.class_id, source.spawn)
        return copy_assignment(client, state, source, return_position), None

    def script_heartbeat(client):
        """Drain expected story and scene updates before confirming the saved phase."""
        client.send(1)
        replies = []
        for opcode, payload in pending_packets(client, 2):
            assert opcode != 10049, "Story objective walking was corrected"
            if opcode == 2:
                return replies
            replies.append((opcode, payload))

    def complete_story_copy(client, state, mission, source):
        """Complete the configured story or interaction phases of a grounded copy."""
        _, role, *_ = state
        copy = mission.copy_scene
        destination = game.scenes[copy.scene_class]
        point = state[3] if state[2] == destination.class_id else enter_copy(client, state, mission, destination)

        def request_event(event):
            """Send the actual client state request for an interaction, or acknowledge its story event."""
            if event.interaction is not None:
                client.send(MISSION_STATE_REQUEST, mission_target_state(mission.mission_id, 2))
            else:
                client.send(*event.request)

        first = copy.events[0]
        if copy.defeat_targets and first.start is not None and first.start[0] == 11370:
            wrong = dict(scalar_fields(first.request[1]))[1] + 1
            client.send(first.request[0], integer(1, wrong))
            replies = script_heartbeat(client)
            assert all(opcode != 10870 for opcode, _ in replies), state
            with web.transaction() as database:
                assert mission_store.current_copy_event(database, role, mission.mission_id) == 0, state
        if first.interaction is not None and not copy.enter_on_accept:
            request_event(first)
            script_heartbeat(client)
            with web.transaction() as database:
                assert mission_store.current_copy_event(database, role, mission.mission_id) == 0, state
        if first.interaction is not None and not copy.enter_on_accept and (len(copy.events) > 1 or copy.defeat_targets):
            point = walk_area(client, state, destination, point, first.interaction)
            request_event(first)
            script_heartbeat(client)
            with web.transaction() as database:
                assert mission_store.current_copy_event(database, role, mission.mission_id) == 1, state
            client.send(LEAVE_COPY_SCENE)
            for _ in range(2):
                assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 3}, state
            point = copy_assignment(client, state, source, copy.return_position)
            with web.transaction() as database:
                assert mission_store.current_copy_event(database, role, mission.mission_id) == 0, state
            walk_area(client, state, source, point, mission.npc.area)
            point = enter_copy(client, state, mission, destination)
        for index, event in enumerate(copy.events, 1):
            if event.interaction is not None:
                point = walk_area(client, state, destination, point, event.interaction)
            request_event(event)
            if index != len(copy.events) or copy.defeat_targets:
                replies = script_heartbeat(client)
                if index != len(copy.events) and copy.events[index].start is not None:
                    assert copy.events[index].start in replies, (state, index)
                with web.transaction() as database:
                    assert mission_store.current_copy_event(database, role, mission.mission_id) == index, state
        if copy.defeat_targets:
            visible = {
                actor[1]: actor[12]
                for opcode, body in replies
                if opcode == 10870
                for field, payload in scalar_fields(body)
                if field == 1
                for actor in (dict(scalar_fields(payload)),)
                if 1 in actor and 12 in actor
            }
            for target_id in copy.defeat_targets:
                target = game.combat_targets[destination.class_id, target_id]
                if not target.requires_defeated:
                    assert visible[target_id] == target.hp, state
            return complete_copy_battle(client, state, mission, source, point)
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
        return copy_assignment(client, state, source, copy.return_position), None

    def reject_continuation(pair, *, reach_giver=False):
        """Refuse an unearned or foreign-profession continuation.

        For a profession transfer, walk to its actual giver. A rejection
        outside the contact radius would not exercise the profession guard.

        Args:
            pair: Persisted checkpoint and ineligible continuation.
            reach_giver: Walk to the giver when testing a missing prerequisite.

        Returns:
            Updated checkpoint after the rejected request and any walk.
        """
        state, mission = pair
        account, role, *_ = state
        saved = state[3]
        with select_role(state) as client:
            if (reach_giver or mission.transfer_profession is not None or mission.access) and mission.npc is not None:
                assert state[2] == mission.npc.scene_class, (state, mission.mission_id)
                scene = game.scenes[mission.npc.scene_class]
                saved = walk_area(client, state, scene, saved, mission.npc.area)
            before, balance = game.role(account, role), holdings(role, mission)
            if mission.transfer_profession is not None and not reach_giver:
                assert before["profession"] != mission.transfer_profession, (state, mission.mission_id)
                with web.transaction() as database:
                    structural = replace(mission, access=None)
                    assert structural.prerequisite_met(database, role), (state, mission.mission_id)
                    if (
                        mission.access
                        and mission.access.professions
                        and before["profession"] not in mission.access.professions
                    ):
                        assert not mission.prerequisite_met(database, role), (state, mission.mission_id)
            client.send(11257, integer(1, mission.mission_id))
            assert wait_for(client, 10482) == {2: 0}, state
            if mission.copy_scene or mission.arrival_scene:
                client.send(MISSION_SPECIAL_OPERATE, integer(1, mission.mission_id))
                client.send(1)
                wait_for(client, 2)
            after = game.role(account, role)
            assert (after["scene_class"], after["scene_instance"]) == (state[2], before["scene_instance"]), state
            assert math.dist(tuple(after[k] for k in "xyz"), saved) < 0.001, state
            assert after["experience"] == before["experience"], state
            assert after["skill_soul"] == before["skill_soul"], state
            assert holdings(role, mission) == balance, state
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission.mission_id) is None, state
        return (*state[:3], saved, *state[4:])

    def wait_for_ride(client, role, mount):
        """Check the selected character's riding update among surrounding players.

        Args:
            client: Acknowledged loopback connection.
            role: Stored character ID.
            mount: Expected positive mount ID or unsigned no-mount sentinel.
        """
        own = next(values for fields in entry_updates(client, MOUNT_DATA) if (values := dict(fields))[1] == role)
        assert own[2] == mount, own

    def complete_training_ride(client, state, mission):
        """Use the earned token and require a persisted mount transition before credit.

        Args:
            client: Acknowledged loopback connection for the accepted mission.
            state: Persisted account, role and scene checkpoint.
            mission: Authored automatic training ride.
        """
        _, role, *_ = state
        ride = mission.mount_ride
        fashion = game.bag.items[ride.item_id].mount_skin.fashion_id
        with web.transaction() as database:
            owned = [skin for skin in load_mount_skins(database, role) if skin.fashion_id == fashion]
            tokens = [stack for stack in load_bag(database, role).values() if stack.item_id == ride.item_id]
        if not owned:
            assert len(tokens) == 1 and tokens[0].quantity == 1, state
            client.send(MOUNT_MOUNT, integer(1, ride.mount_id))
            script_heartbeat(client)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED, state
            client.send(USE_ITEM, integer(1, 0) + integer(2, tokens[0].guid) + integer(3, 1))
            script_heartbeat(client)
            with web.transaction() as database:
                assert all(stack.item_id != ride.item_id for stack in load_bag(database, role).values()), state
                (skin,) = [skin for skin in load_mount_skins(database, role) if skin.fashion_id == fashion]
                assert not skin.expires_at and not skin.riding, state
        client.send(MOUNT_MARK, integer(1, ride.mount_id))
        assert wait_for(client, MOUNT_MARK_RESULT) == {1: ride.mount_id, 2: 0}, state
        client.send(MOUNT_MOUNT, integer(1, ride.mount_id))
        wait_for_ride(client, role, ride.mount_id)
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
            assert any(skin.auto_mount_id == ride.mount_id and skin.riding for skin in load_mount_skins(database, role))
        client.send(MOUNT_UNMOUNT, integer(1, ride.mount_id))
        wait_for_ride(client, role, 2**64 - 1)
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state

    def complete_arrival_battle(client, state, mission, saved, before, balance):
        """Use the accepted-stage portal and defeat only the private encounter.

        Args:
            client: Acknowledged loopback connection inside its private arrival scene.
            state: Persisted account, role and journey checkpoint.
            mission: Authored private defeat objective.
            saved: Current confirmed position.
            before: Role attributes before the objective.
            balance: Reward balances before the objective.

        Returns:
            Updated private checkpoint after the successful battle.
        """
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]
        actor = next(
            npc
            for npc in scene.npcs
            if (target := game.combat_targets.get((scene.class_id, npc.server_id))) is not None
            and target.requires_mission == mission.mission_id
        )
        attack = game.attacks[game.role(account, role)["profession"]]
        area = MissionArea(actor.position, min(0.9, attack.effect.radius))
        try:
            route_to(scene, saved, area, cooperative=True)
        except AssertionError:
            (portal,) = [item for item in scene.mission_portals if item.mission_id == mission.mission_id]
            walk_area(client, state, scene, saved, portal.entrance)
            client.send(11800, integer(1, portal.portal_id))
            packet = wait_for(client, 12856)
            assert packet[1] == role, state
            assert tuple(packet[tag] for tag in (2, 3, 4)) == tuple(
                struct.pack("<f", axis) for axis in portal.destination
            ), state
            assert wait_for(client, 11804)[1] > 0, state
            persisted = game.role(account, role)
            saved = tuple(persisted[axis] for axis in "xyz")
            assert math.dist(saved, portal.destination) < 0.001, state
            assert (persisted["scene_class"], persisted["scene_instance"]) == (scene.class_id, role), state
            assert holdings(role, mission) == balance, state
        saved = defeat_targets(client, state, mission, scene, saved)
        check_reward(state, mission, before, balance)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
        return account, role, scene.class_id, saved, mission.mission_id, key

    def complete_arrival_report(client, state, mission, saved, before, balance):
        """Verify that a private endpoint cannot pay until the correct recipient is reached."""
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        saved = walk_area(client, state, scene, saved, mission.action, require_step=True)
        assert holdings(role, mission) == balance, state
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.COMPLETED, state
        client.send(LEAVE_COPY_SCENE)
        if mission.remote_arrival_report:
            public = game.scenes[scene.exit_to]
            saved = copy_assignment(client, state, public, scene.exit_position or public.spawn)
            assert holdings(role, mission) == balance, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
            saved = walk_area(client, state, public, saved, mission.turn_in_npc.area)
            turn_in(client, mission.mission_id, key)
            check_reward(state, mission, before, balance)
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
            return account, role, public.class_id, saved, mission.mission_id, key
        assert wait_for(client, 10954)[1] == scene.exit_to, state
        wait_for(client, 12507)
        client.send(10276, integer(1, 1))
        script_heartbeat(client)
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        assert not game.transfer_role(account, role, scene.class_id), state
        client.send(MISSION_SPECIAL_OPERATE, integer(1, mission.mission_id))
        assignment = wait_for(client, 10954)
        assert (assignment[1], assignment[2], assignment[5]) == (scene.class_id, role, role), state
        saved = coordinates(assignment)
        wait_for(client, 12507)
        client.send(10276, integer(1, 1))
        script_heartbeat(client)
        (portal,) = [item for item in scene.mission_portals if item.mission_id == mission.mission_id]
        try:
            route_to(scene, saved, mission.action, cooperative=True)
        except AssertionError:
            walk_area(client, state, scene, saved, portal.entrance)
            client.send(11800, integer(1, portal.portal_id))
            reply = wait_for(client, 12856)
            assert reply[1] == role, state
            assert wait_for(client, 11804)[1] > 0, state
            saved = tuple(game.role(account, role)[axis] for axis in "xyz")
            assert math.dist(saved, portal.destination) < 0.001, state
        saved = walk_area(client, state, scene, saved, mission.action)
        assert holdings(role, mission) == balance, state
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.COMPLETED, state
        turn_in(client, mission.mission_id, key)
        check_reward(state, mission, before, balance)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
        return account, role, scene.class_id, saved, mission.mission_id, key

    def complete_choice(client, state, mission, saved, before, balance):
        """Choose one local menu option and confirm that the opposite option stays locked."""
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]
        saved = walk_area(client, state, scene, saved, mission.turn_in_npc.area)
        index = 1 if account.endswith("right") else int(key.split(":")[0]) % 2
        selected = mission.choice[index]
        other = mission.choice[1 - index]

        def send_choice(option, target_state):
            """Send the explicit local test selection through the mission dispatcher."""
            client.send(
                MISSION_STATE_REQUEST,
                integer(1, mission.mission_id) + integer(2, option) + integer(3, target_state),
            )

        send_choice(2, mission_store.COMPLETED)
        send_choice(index, mission_store.ACCEPTED)
        script_heartbeat(client)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED, state
            assert mission_store.selected_successor(database, role, mission.mission_id) is None, state
            assert all(mission_store.mission_stage(database, role, child) is None for child in mission.choice), state
        assert holdings(role, mission) == balance, state

        send_choice(index, mission_store.COMPLETED)
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
        accepted = wait_for(client, 10482)
        assert accepted[2] == 1, (state, selected)
        case.assert_mission_entry(accepted[1], selected, mission_store.ACCEPTED)
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
        check_reward(state, mission, before, balance)
        awarded = holdings(role, mission)

        send_choice(1 - index, mission_store.COMPLETED)
        script_heartbeat(client)
        client.send(11257, integer(1, other))
        assert wait_for(client, 10482) == {2: 0}, state
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        assert holdings(role, mission) == awarded, state
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
            assert mission_store.selected_successor(database, role, mission.mission_id) == selected, state
            assert mission_store.mission_stage(database, role, selected) == mission_store.ACCEPTED, state
            assert mission_store.mission_stage(database, role, other) is None, state
            assert not missions[other].prerequisite_met(database, role), state
        choice_selections.setdefault(account, {})[mission.mission_id] = selected
        return account, role, mission.scene_class, saved, mission.mission_id, key

    def complete_continuation(pair):
        """Resume an objective, complete it, and verify exactly one reward.

        Fee and level objectives must use progress earned by the character.
        A fee is settled directly at delivery and a level objective is ready
        only once its required level has been reached.

        Args:
            pair: Saved checkpoint and accepted continuation.

        Returns:
            New checkpoint and an optional pending timed victory.
        """
        state, mission = pair
        account, role, _, saved, _, key = state
        scene = game.scenes[mission.scene_class]
        opening = mission.copy_scene if mission.copy_scene and state[2] == mission.copy_scene.scene_class else None
        with select_role(state, copy=opening) as client:
            before = game.role(account, role)
            ready = (
                mission.complete_on_accept
                or mission.countdown_seconds
                or (mission.reach_level is not None and before["level"] >= mission.reach_level)
            )
            waiting = mission.arrival_scene or mission.copy_scene and state[2] != mission.copy_scene.scene_class
            check_saved_mission(client, mission.mission_id, 2 if ready else 3 if waiting else 1)
            if mission.area_prerequisite is not None:
                with web.transaction() as database:
                    assert mission.area_met(database, role), state
                    assert (
                        mission_store.mission_stage(database, role, mission.area_prerequisite.area_mission_id) is None
                    )
            if mission.pickup_prerequisite is not None:
                with web.transaction() as database:
                    assert mission.pickup_met(database, role), state
                    assert (
                        mission_store.mission_stage(database, role, mission.pickup_prerequisite.pickup_mission_id)
                        is None
                    )
            balance = holdings(role, mission)
            deadline = None
            serial = None
            can_pay = (
                mission.pay_silver is not None
                and balance[0] >= mission.pay_silver
                and scene.reaches_objective(saved, mission.turn_in_npc.area)
            )
            if not ready and not can_pay:
                client.send(12895, integer(1, mission.mission_id))
                assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
            if mission.reach_level is not None:
                assert ready, (state, mission.mission_id, "missing earned level", before["level"], mission.reach_level)
            if mission.pay_silver is not None:
                assert balance[0] >= mission.pay_silver, (
                    state,
                    mission.mission_id,
                    "missing earned silver",
                    balance[0],
                    mission.pay_silver,
                )
            if mission.choice is not None:
                return complete_choice(client, state, mission, saved, before, balance), None
            if mission.arrival_scene:
                return complete_arrival(client, state, mission, before, balance), None
            if mission.mount_ride is not None:
                complete_training_ride(client, state, mission)
                check_reward(state, mission, before, balance)
                return (account, role, mission.scene_class, saved, mission.mission_id, key), None
            if mission.turn_in_on_public_move:
                return complete_walk_reward(client, state, mission, saved, before, balance), None
            if mission.turn_in_on_move:
                return complete_arrival_walk(client, state, mission, saved, before, balance), None
            if mission.arrival_report:
                return complete_arrival_report(client, state, mission, saved, before, balance), None
            if mission.turn_in_on_defeat:
                return complete_arrival_battle(client, state, mission, saved, before, balance), None
            if mission.copy_scene and mission.copy_scene.events:
                saved, deadline = complete_story_copy(client, state, mission, scene)
            elif mission.copy_scene:
                saved, deadline = defeat_copy_targets(client, state, mission, scene)
            elif mission.refine_gear is not None:
                saved, refined = complete_refinement(client, state, mission, web, game, walk_area)
                item_id, guid, rank = refined
                refined_items[role, item_id, guid] = rank
            elif mission.read_message:
                client.send(MISSION_STATE_REQUEST, mission_target_state(mission.mission_id, mission_store.COMPLETED))
                assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
                assert holdings(role, mission) == balance
            elif mission.speak:
                if mission.visit_before_speech is not None:
                    saved = walk_area(client, state, scene, saved, mission.visit_before_speech, require_step=True)
                contact = mission.turn_in_npc
                saved = walk_area(client, state, scene, saved, contact.area)
                binding = game.relocated_contacts.get((scene.class_id, contact.data_id))
                contact_xz = contact.area.position[::2]
                (actor,) = (
                    npc
                    for npc in scene.npcs
                    if npc.data_id == contact.data_id
                    and (
                        npc.position[::2] == contact_xz
                        or (binding and binding[0].turn_in_npc.area.position[::2] == contact_xz and binding[1] == npc)
                    )
                )
                client.send(
                    MISSION_OPERATE_NPC, integer(1, mission.mission_id) + integer(3, 3) + integer(4, actor.server_id)
                )
                assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
            elif mission.loot:
                saved = defeat_targets(client, state, mission, scene, saved)
            elif not ready and mission.pay_silver is None:
                if state[2] != scene.class_id:
                    state = enter_cross_map_portal(
                        client, state, mission, web, game, walk_area, copy_assignment, holdings, before, balance
                    )
                    saved = state[3]
                portals = [
                    p
                    for p in scene.mission_portals
                    if p.mission_id == mission.mission_id and getattr(p, "destination_scene", None) is None
                ]
                if portals:
                    (portal,) = portals
                    walk_area(client, state, scene, saved, portal.entrance)
                    client.send(11800, integer(1, portal.portal_id))
                    forced = wait_for(client, 12856)
                    assert forced[1] == role
                    assert tuple(forced[i] for i in (2, 3, 4)) == tuple(
                        struct.pack("<f", axis) for axis in portal.destination
                    )
                    serial = wait_for(client, 11804)[1]
                    assert serial > 0
                    persisted = game.role(account, role)
                    saved = tuple(persisted[k] for k in "xyz")
                    assert math.dist(saved, portal.destination) < 0.001, state
                    with web.transaction() as database:
                        assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
                saved = walk_area(
                    client, state, scene, saved, mission.action, require_step=not mission.requires_interaction
                )
                check_reach_after_walk(client, mission, web, role)
            if deadline is not None:
                persisted = game.role(account, role)
                assert persisted["scene_class"] == mission.copy_scene.scene_class, state
                assert persisted["experience"] == before["experience"], state
                assert persisted["skill_soul"] == before["skill_soul"], state
                assert holdings(role, mission) == balance, state
                expected_return = (account, role, mission.scene_class, saved, state[4], key)
                return expected_return, (deadline, before, balance)
            result = finish_continuation(client, state, mission, saved, before, balance)
            landing = scene.jump_landing
            if serial is not None and landing is not None and landing.mission_id == mission.mission_id:
                start = walk_area(client, result, scene, result[3], landing.departure)
                descend(client, role, serial, start, landing.landing.position)
                persisted = game.role(account, role)
                saved = tuple(persisted[k] for k in "xyz")
                assert math.dist(saved, landing.landing.position) < 0.001, state
                result = account, role, scene.class_id, saved, mission.mission_id, key
            return result, None

    def complete_arrival(client, state, mission, before, balance):
        """Require authoritative assignment, acknowledgment and one automatic reward."""
        account, role, _, _, _, key = state
        destination = game.scenes[mission.arrival_scene]
        client.send(MISSION_SPECIAL_OPERATE, integer(1, mission.mission_id))
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 1}, state
        packet = wait_for(client, 10954)
        assert (packet[1], packet[2], packet[5]) == (destination.class_id, role, role), state
        point = coordinates(packet)
        assert math.dist(point, destination.spawn) < 0.001
        player = wait_for(client, 12507)
        assert (player[2], player[3], player[4]) == (role, destination.class_id, role), state
        current = game.role(account, role)
        assert (current["scene_class"], current["scene_instance"]) == (destination.class_id, role), state
        assert current["experience"] == before["experience"]
        assert holdings(role, mission) == balance
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED
            assert mission_store.mission_arrival(database, role, mission.mission_id) == destination.class_id
        client.send(10276, integer(1, 1))
        assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
        check_reward(state, mission, before, balance)
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        return exit_completed_arrival(
            client,
            (account, role, destination.class_id, point, mission.mission_id, key),
            mission,
            web,
            game,
            deferred[account],
            by_parent.get(mission.mission_id, ()),
            copy_assignment,
            portal_sources=portal_sources,
        )

    def complete_arrival_walk(client, state, mission, saved, before, balance):
        """Resume a private arrival stage and prove movement causes its only reward.

        Args:
            client: Acknowledged loopback connection inside the private scene.
            state: Persisted account, role and journey checkpoint.
            mission: Authored private walking objective.
            saved: Current confirmed position.
            before: Role attributes before the objective.
            balance: Reward balances before the objective.

        Returns:
            Private checkpoint or confirmed source map after an explicit exit.
        """
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]
        if any(missions[parent].arrival_scene is not None for parent in mission.prerequisites):
            client.send(LEAVE_COPY_SCENE)
            packet = wait_for(client, 10954)
            assert packet[1] == scene.exit_to, state
            wait_for(client, 12507)
            client.send(10276, integer(1, 1))
            script_heartbeat(client)
            assert not game.transfer_role(account, role, scene.class_id), state
            client.send(MISSION_SPECIAL_OPERATE, integer(1, mission.mission_id))
            packet = wait_for(client, 10954)
            assert (packet[1], packet[2], packet[5]) == (scene.class_id, role, role), state
            saved = coordinates(packet)
            assert math.dist(saved, scene.spawn) < 0.001, state
            wait_for(client, 12507)
            client.send(10276, integer(1, 1))
            script_heartbeat(client)
            assert game.role(account, role)["experience"] == before["experience"], state
            assert holdings(role, mission) == balance, state
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.ACCEPTED, state

        finished = complete_walk_reward(client, state, mission, saved, before, balance)
        return exit_completed_arrival(
            client,
            finished,
            mission,
            web,
            game,
            deferred[account],
            by_parent.get(mission.mission_id, ()),
            copy_assignment,
            portal_sources=portal_sources,
        )

    def complete_walk_reward(client, state, mission, saved, before, balance):
        """Verify the actual movement-triggered delivery and its unique reward.

        Args:
            client: Acknowledged loopback connection.
            state: Persisted account, role and journey checkpoint.
            mission: Authored public or private walking objective.
            saved: Current confirmed position.
            before: Role attributes before the objective.
            balance: Reward balances before the objective.

        Returns:
            Updated checkpoint after the successful movement.
        """
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]

        def verify_turn_in():
            """Read the actual movement-triggered completion and reward acknowledgements."""
            assert wait_for(client, MISSION_STATE) == {1: mission.mission_id, 2: 0, 3: 2}, state
            if follow_up := mission.auto_accept_next:
                accepted = wait_for(client, 10482)
                assert accepted[2] == 1, (state, follow_up)
                case.assert_mission_entry(accepted[1], follow_up, 1)
                if missions[follow_up].complete_on_accept:
                    for stage in (1, 2):
                        assert wait_for(client, MISSION_STATE) == {1: follow_up, 2: 0, 3: stage}, state
                elif missions[follow_up].pay_silver is not None or missions[follow_up].reach_level is not None:
                    assert wait_for(client, MISSION_STATE) == {1: follow_up, 2: 0, 3: 1}, state
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state

        saved = walk_area(client, state, scene, saved, mission.action, require_step=True, on_arrival=verify_turn_in)
        check_reward(state, mission, before, balance)
        with web.transaction() as database:
            assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
        client.send(13032, position(saved))
        client.send(12895, integer(1, mission.mission_id))
        assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        return account, role, scene.class_id, saved, mission.mission_id, key

    def finish_continuation(client, state, mission, saved, before, balance):
        """Commit the completed objective once and compare all configured reward fields."""
        account, role, _, _, _, key = state
        scene = game.scenes[mission.scene_class]
        if mission.turn_in_on_return:
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission.mission_id) == mission_store.TURNED_IN, state
        elif mission.turn_in_on_interaction:
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 1}, state
            client.send(12895, integer(1, mission.mission_id))
            assert wait_for(client, 12550) == {1: mission.mission_id, 2: 0}, state
        else:
            saved = finish_public_report(client, state, mission, scene, saved, walk_area, turn_in)
        check_reward(state, mission, before, balance)
        if mission.pickup_prerequisite is not None:
            with web.transaction() as database:
                assert mission.pickup_met(database, role), state
                assert (
                    mission_store.mission_stage(database, role, mission.pickup_prerequisite.pickup_mission_id) is None
                )
        follow_up = missions.get(mission.auto_accept_next)
        if follow_up is not None and follow_up.mount_ride is not None:
            ride = follow_up.mount_ride
            fashion = game.bag.items[ride.item_id].mount_skin.fashion_id
            with web.transaction() as database:
                owned = [skin for skin in load_mount_skins(database, role) if skin.fashion_id == fashion]
                tokens = [stack for stack in load_bag(database, role).values() if stack.item_id == ride.item_id]
                assert owned or sum(stack.quantity for stack in tokens) == 1, state
        return (
            account,
            role,
            state[2] if mission.personal_level_report else mission.scene_class,
            saved,
            mission.mission_id,
            key,
        )

    def finish_pending_victory(pending):
        """Restore the expired result from storage and deliver its still unclaimed reward."""
        state, mission, (_, before, balance) = pending
        account, role, *_ = state
        with select_role(state) as client:
            check_saved_mission(client, mission.mission_id, mission_store.COMPLETED)
            persisted = game.role(account, role)
            assert persisted["experience"] == before["experience"], state
            assert persisted["skill_soul"] == before["skill_soul"], state
            assert holdings(role, mission) == balance, state
            with web.transaction() as database:
                assert mission_store.result_until(database, role, mission.mission_id) is None, state
            return finish_continuation(client, state, mission, state[3], before, balance)

    def check_continuation_restart(state):
        """Reject another reward after reopening the persisted completed task."""
        account, role, _, _, mission_id, _ = state
        mission = missions[mission_id]
        with select_role(state) as client:
            before = game.role(account, role)
            balance = holdings(role, mission)
            if mission.mount_ride is not None:
                mount = mission.mount_ride.mount_id
                script_heartbeat(client)
                client.send(MOUNT_MOUNT, integer(1, mount))
                wait_for_ride(client, role, mount)
                client.send(MOUNT_UNMOUNT, integer(1, mount))
                wait_for_ride(client, role, 2**64 - 1)
            for _ in range(3):
                if mission.requires_interaction or mission.read_message or mission.personal_level_report:
                    client.send(MISSION_STATE_REQUEST, mission_target_state(mission_id, 2))
                client.send(12895, integer(1, mission_id))
            for _ in range(3):
                assert wait_for(client, 12550) == {1: mission_id, 2: 0}, state
            after = game.role(account, role)
            assert after["experience"] == before["experience"], state
            assert after["skill_soul"] == before["skill_soul"], state
            assert holdings(role, mission) == balance, state
            if mission.title_id is not None:
                assert mission.title_id in balance[2], state
            with web.transaction() as database:
                assert mission_store.mission_stage(database, role, mission_id) == mission_store.TURNED_IN
                for (refined_role, item_id, guid), rank in refined_items.items():
                    if refined_role == role:
                        assert refinement_levels(database, role, item_id).get(guid) == rank, state
            if mission.arrival_scene and state[2] == mission.arrival_scene:
                arrival = game.scenes[mission.arrival_scene]
                exit_scene = game.scenes[arrival.exit_to]
                client.send(LEAVE_COPY_SCENE)
                point = copy_assignment(client, state, exit_scene, arrival.exit_position or exit_scene.spawn)
                assert not game.transfer_role(account, role, arrival.class_id), state
                client.send(MISSION_SPECIAL_OPERATE, integer(1, mission_id))
                client.send(1)
                wait_for(client, 2)
                with web.transaction() as database:
                    assert mission_store.mission_arrival(database, role, mission_id) is None
                assert game.role(account, role)["scene_class"] == exit_scene.class_id
                assert holdings(role, mission) == balance
                return account, role, exit_scene.class_id, point, mission_id, state[5]
            return state

    with serve() as (web, game), ThreadPoolExecutor(12) as pool:
        states = [state for state in pool.map(create_and_walk, models) if state is not None]
        assert len(states) == len(allowed)
        if not interrupt and rounds:
            start = clock()
            measured = monotonic()
            for cycle in range(1, rounds + 1):
                clock.until(start + cycle * interval)
                shift = cycle % len(states)
                list(pool.map(reconnect, states[shift:] + states[:shift]))
                print(
                    f"Reconnect {cycle}/{rounds} at world +{clock() - start:.1f}s, elapsed {monotonic() - measured:.1f}s",
                    flush=True,
                )
    if interrupt:
        with serve() as (web, game), ThreadPoolExecutor(12) as pool:
            list(pool.map(lambda state: reconnect(state, at_guide=True), states))
    with serve() as (web, game), ThreadPoolExecutor(12) as pool:
        list(pool.map(reconnect, states))

    latest = {state[0]: state for state in states}
    delivered = {state[0]: [state[4]] for state in states}
    if interrupt and args.game_guide_delivery_limits:
        rows = localized_rows(args.game_profession_cdn_root, "MisBase", None, ("LimitID",))
        selected = {i for i, row in rows.items() if int(row["LimitID"]) in args.game_guide_delivery_limits}
        assert len(selected) == len(args.game_guide_delivery_limits)
        by_parent = {}
        for key in selected:
            for parent in missions[key].prerequisites:
                assert parent not in by_parent, parent
                by_parent[parent] = missions[key]
        covered = set()
        stage = [(state, by_parent[state[4]]) for state in states if state[4] in by_parent]
        while stage:
            with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                list(pool.map(accept_delivery, stage))
            with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                moved = list(pool.map(complete_delivery, stage))
            keys = {mission.mission_id for _, mission in stage}
            print(f"Guide deliveries {sorted(keys)} verified across {len(stage)} roles", flush=True)
            covered.update(keys)
            for state, (_, mission) in zip(moved, stage, strict=True):
                latest[state[0]] = (*state[:4], mission.mission_id, state[5])
                delivered[state[0]].append(mission.mission_id)
            stage = [
                (state, by_parent[mission.mission_id])
                for state, (_, mission) in zip(moved, stage, strict=True)
                if mission.mission_id in by_parent
            ]
        assert covered == selected

    if selected_rules:
        selected = set(selected_rules)
        by_parent = {}
        for key in selected:
            for parent in missions[key].prerequisites:
                by_parent.setdefault(parent, []).append(missions[key])
        careers = {}
        for state in latest.values():
            careers.setdefault(int(state[5].split(":")[0]), state)
        assert set(careers) == set(scenes)

        deferred, considered = {}, {}

        def candidates(states, *, include_history=False):
            """Schedule one continuation per role and collect denied branches.

            Args:
                states: Current checkpoint for each active character.
                include_history: Include all previously delivered guide missions.

            Returns:
                Eligible continuations and rejected profession branches, each
                paired with its current checkpoint.
            """
            allowed, denied = [], []
            for state in states:
                account = state[0]
                mission, refused = next_continuation(
                    state,
                    by_parent,
                    missions,
                    deferred.setdefault(account, []),
                    considered.setdefault(account, set()),
                    completed_parents=delivered[account][:-1] if include_history else (),
                    selected_successors=choice_selections.get(account, {}),
                    portal_sources=portal_sources,
                )
                denied.extend((state, mission) for mission in refused)
                if mission is not None:
                    allowed.append((state, mission))
            return allowed, denied

        stage, denied = candidates(careers.values(), include_history=True)
        if independent:
            with serve() as (web, game):
                for key in independent:
                    mission = missions[key]
                    job, sex = independent_model(mission, allowed)
                    suffixes = ("", "right") if key in choice_roots else ("",)
                    for suffix in suffixes:
                        account = f"offer{key}{suffix}"
                        role = game.create_role(account, f"Offer{key}{suffix}", {2: sex, 3: job}, [])["id"]
                        scene = game.scenes[mission.scene_class]
                        start = mission.npc.area.position
                        assert game.save_position(
                            account, role, start, scene=scene, ground_profile=scene.ground_profile
                        )
                        stage.append(((account, role, scene.class_id, start, None, f"{job}:{sex}"), mission))
        covered, completed = set(), {}
        while stage or denied:
            if denied:
                current = {state[0]: state for state, _ in denied}
                with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                    for mission_id in sorted({mission.mission_id for _, mission in denied}):
                        pairs = [
                            (current[state[0]], mission)
                            for state, mission in denied
                            if mission.mission_id == mission_id
                        ]
                        for state in pool.map(reject_continuation, pairs):
                            current[state[0]] = state
                stage = [(current.get(state[0], state), mission) for state, mission in stage]
                completed.update({account: state for account, state in current.items() if account in completed})
                latest.update({account: state for account, state in current.items() if account not in completed})
                print(
                    f"Rejected profession branches {sorted({mission.mission_id for _, mission in denied})} across {len(denied)} roles",
                    flush=True,
                )
            if not stage:
                break
            areas = [index for index, (_, mission) in enumerate(stage) if mission.area_prerequisite is not None]
            if areas:
                for max_new in (1, None):
                    with serve() as (web, game):
                        for index in areas:
                            state, mission = stage[index]
                            state = collect_area_prerequisite(
                                state, mission, web, game, clock, select_role, walk_area, max_new=max_new
                            )
                            stage[index] = (state, mission)
                print(
                    f"Client areas {sorted({stage[index][1].area_prerequisite.area_mission_id for index in areas})}"
                    f" verified across {len(areas)} roles",
                    flush=True,
                )
            pickups = [index for index, (_, mission) in enumerate(stage) if mission.pickup_prerequisite is not None]
            if pickups:
                with serve() as (web, game):
                    for index in pickups:
                        state, mission = stage[index]
                        state = collect_pickup_prerequisite(state, mission, web, game, clock, select_role, walk_area)
                        stage[index] = (state, mission)
                print(
                    f"Client pickups {sorted({stage[index][1].pickup_prerequisite.pickup_mission_id for index in pickups})}"
                    f" verified across {len(pickups)} roles",
                    flush=True,
                )
            with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                accepted = list(pool.map(accept_continuation, stage))
            stage = [(state, mission) for state, (_, mission) in zip(accepted, stage, strict=True)]
            countdown = max((mission.countdown_seconds or 0 for _, mission in stage), default=0)
            if countdown:
                clock.until(clock() + countdown)
            with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                results = list(pool.map(complete_continuation, stage))
            moved = [state for state, _ in results]
            pending_indices = [index for index, (_, pending) in enumerate(results) if pending is not None]
            if pending_indices:
                clock.until(max(results[index][1][0] for index in pending_indices) / 1000)
                pending = [(moved[index], stage[index][1], results[index][1]) for index in pending_indices]
                with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                    finished = list(pool.map(finish_pending_victory, pending))
                for index, state in zip(pending_indices, finished, strict=True):
                    moved[index] = state
                print(f"Restored {len(pending_indices)} timed copy victories after restart", flush=True)
            keys = {mission.mission_id for _, mission in stage}
            print(f"Authored continuations {sorted(keys)} verified across {len(stage)} roles", flush=True)
            covered.update(keys)
            completed.update({state[0]: state for state in moved})
            stage, denied = candidates(moved)
        assert covered == selected
        with serve() as (web, game), ThreadPoolExecutor(12) as pool:
            restored = list(pool.map(check_continuation_restart, completed.values()))
            covered_choices = {}
            with web.transaction() as database:
                for account, selections in choice_selections.items():
                    role = completed[account][1]
                    for parent, selected_child in selections.items():
                        assert mission_store.selected_successor(database, role, parent) == selected_child
                        assert mission_store.mission_stage(database, role, selected_child) == mission_store.TURNED_IN
                        (other,) = set(missions[parent].choice) - {selected_child}
                        assert mission_store.mission_stage(database, role, other) is None
                        covered_choices.setdefault(parent, set()).add(selected_child)
            assert covered_choices == {
                key: set(missions[key].choice) for key in selected if missions[key].choice is not None
            }
        completed.update({state[0]: state for state in restored})
        for mission_id in sorted(key for key, rule in selected_rules.items() if rule.prerequisite_alternatives):
            mission = missions[mission_id]
            with serve() as (web, game), ThreadPoolExecutor(12) as pool:
                with web.transaction() as database:
                    denied = [
                        (state, mission)
                        for state in (latest | completed).values()
                        if state[2] == mission.copy_source_scene_class
                        and not mission.prerequisite_met(database, state[1])
                    ]
                assert denied, (mission_id, "missing negative test")
                moved = list(pool.map(lambda pair: reject_continuation(pair, reach_giver=True), denied))
                completed.update({state[0]: state for state in moved})
            print(f"Rejected missing alternative for {mission_id} across {len(denied)} roles", flush=True)

    identity = xp_profile_id(primary, options)
    with serve() as (_, game):
        for account, role, _, _, _, model in states:
            current = game.role(account, role)
            print(
                json.dumps(
                    {
                        "event": "game_xp_supply_witness",
                        "profile_id": identity,
                        "model": model,
                        "receipts": natural_receipts[account],
                        "final": [current["level"], current["experience"]],
                    }
                ),
                flush=True,
            )
