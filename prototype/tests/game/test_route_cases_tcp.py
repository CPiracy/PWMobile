"""Verify the second F3 pack on mounted terrain through local sockets."""

import os
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import fields
from acceptance_navigation import route_to
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_movement_route import assign, perform_jump, prepare_source
from test_read_message_quest import packets_through_heartbeat
from test_travel_passages_tcp import mission_stage

from pwm.db import missions as mission_store
from pwm.game.global_flight import practice_surface
from pwm.game.global_game import ENTER_SCENE, LEAVE_COPY_SCENE
from pwm.game.global_missions import ACCEPTED, COMPLETED, MISSION_STATE, TURNED_IN, WAIT_ENTER_COPY_SCENE, MissionArea


@pytest.fixture(scope="module")
def composed_cases():
    """Load the operator's F3 profile once before isolated listener tests."""
    selected = os.environ.get("PWM_ROUTE_CASE_PROFILE")
    if selected is None:
        pytest.skip("composed route case profile was not selected")
    with pytest.MonkeyPatch.context() as config:
        config.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def create_role(case, world, game):
    """Create and assign a fresh role before seeding only the entry prerequisite."""
    with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        role = case.create(client, "RouteCaseRunner", profession=1)
        assign(case, client, role, game.start_scenes.get(1, game.scene).class_id)
    return role


def open_mission(case, client, key):
    """Accept an eligible quest and verify premature manual completion is rejected."""
    client.send(11257, integer(1, key))
    assert case.reply(client, 10482)[2] == 1
    client.send(12895, integer(1, key))
    assert case.reply(client, 12550) == {1: key, 2: 0}


def walk(case, client, points):
    """Send accepted movement requests in configured order."""
    for point in points:
        client.send(13032, position(point))
        case.barrier(client)


@pytest.mark.parametrize(
    ("first", "keys"),
    [(2711, (2711,)), (2793, (2793, 2794, 2795)), (2997, (2997,)), (3264, (3264,)), (3278, (3278,)), (3403, (3403,))],
)
def test_mounted_movement_requires_jump_or_flight(tmp_path, composed_cases, first, keys):
    """Require the authored native motion before awarding each checkpoint."""
    case = walk_fixture.ArrivalWalkTest()
    with serve_profile(composed_cases, tmp_path / "motion.sqlite", fixture.ACCOUNTS) as (world, game):
        role = create_role(case, world, game)
        entry = game.missions[first]
        public, scene = game.scenes[entry.scene_class], game.scenes[entry.arrival_scene or entry.scene_class]
        prepare_source(game, world, role, entry, entry.access.min_level)
        if first == 3403:
            with world.transaction(write=True) as db:
                assert mission_store.accept(db, role, 3400, TURNED_IN, None)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            serial = assign(case, client, role, public.class_id, jump=entry.arrival_scene is None)
            open_mission(case, client, first)
            if entry.arrival_scene is not None:
                client.send(11385, integer(1, first))
                serial = assign(
                    case, client, role, scene.class_id, jump=entry.movement_checkpoint.mode == "jump", instance=role
                )
            assert mission_stage(world, role, first) == ACCEPTED
            origin = scene.spawn if entry.arrival_scene is not None else entry.npc.area.position
            for key in keys:
                checkpoint = game.missions[key].movement_checkpoint
                target = checkpoint.landing.position
                if checkpoint.mode == "fly":
                    flight = scene.practice_flight
                    assert flight is not None
                    client.send(10285, position(scene.spawn) + integer(4, flight.aircraft_id))
                    assert case.reply(client, 10721)[2] == 1
                    steps = tuple(
                        tuple(
                            start + (end - start) * (index / 5) for start, end in zip(scene.spawn, target, strict=True)
                        )
                        for index in range(1, 6)
                    )
                    walk(case, client, steps)
                    landing = practice_surface(scene.ground, target, highest=flight.highest_surface)
                    client.send(10944, position(landing) + integer(4, flight.aircraft_id))
                    assert case.reply(client, 10721)[2] == 0
                else:
                    departure = checkpoint.departure
                    if origin != departure.position:
                        walk(case, client, (*route_to(scene, origin, departure, dry_only=True), departure.position))
                    perform_jump(case, client, departure.position, target, serial)
                assert mission_stage(world, role, key) == TURNED_IN
                origin = target
            if first == 3403:
                clear_sacred_hall(case, client, world, game, role, scene, landing)


def resume_hall_report(case, client, world, game, role, scene, stage):
    """Retry the same private report from the qualified public entrance."""
    client.send(LEAVE_COPY_SCENE)
    waiting = case.reply(client, MISSION_STATE)
    assert (waiting[1], waiting[3]) == (3404, WAIT_ENTER_COPY_SCENE)
    assign(case, client, role, scene.exit_to)
    if stage == ACCEPTED:
        entrance = game.missions[3403].npc.area
        outside = (entrance.position[0] + 1.5, *entrance.position[1:])
        assert not game.scenes[scene.exit_to].reaches_objective(outside, entrance)
        walk(case, client, (outside,))
        client.send(11385, integer(1, 3404))
        assert not fields(packets_through_heartbeat(client), ENTER_SCENE)
        with world.transaction() as db:
            assert mission_store.mission_arrival(db, role, 3403) is None
            assert mission_store.active_objective_count(db, role, 3404) == 3
        walk(case, client, (entrance.position,))
    client.send(11385, integer(1, 3404))
    state = case.reply(client, MISSION_STATE)
    assert (state[1], state[3]) == (3404, stage)
    assign(case, client, role, scene.class_id, instance=role)
    with world.transaction() as db:
        assert mission_store.mission_arrival(db, role, 3403) == scene.class_id
    return scene.spawn


def clear_sacred_hall(case, client, world, game, role, scene, current):
    """Defeat six distinct defenders and report in the hall before the next fight."""
    moment = [1000.0]
    quest = game.missions[3404]
    defenders = sorted(
        (
            actor
            for actor in scene.npcs
            if (target := game.combat_targets.get((scene.class_id, actor.server_id))) is not None
            and target.requires_mission == quest.mission_id
        ),
        key=lambda actor: actor.server_id,
    )
    assert len(defenders) == 6
    assert {actor.data_id for actor in defenders} == {6622}
    assert mission_stage(world, role, quest.mission_id) == ACCEPTED
    for count, actor in enumerate(defenders, start=1):
        spot = MissionArea(actor.position, 0.65)
        walk(case, client, (*route_to(scene, current, spot), spot.position))
        current = spot.position
        defeat(case, client, game, scene, quest.mission_id, moment, defender_id=actor.server_id)
        client.send(12895, integer(1, quest.mission_id))
        assert case.reply(client, 12550) == {1: quest.mission_id, 2: 0}
        assert mission_stage(world, role, 3405) is None
        if count < len(defenders):
            with patch("pwm.game.global_game.time_ns", lambda: int(moment[0] * 1_000_000_000)):
                client.send(12890, integer(1, 50101) + integer(2, actor.server_id))
                case.barrier(client)
            moment[0] += 1.1
            if count == 3:
                current = resume_hall_report(case, client, world, game, role, scene, ACCEPTED)
            with world.transaction() as db:
                assert mission_store.active_objective_count(db, role, quest.mission_id) == count
        else:
            assert mission_stage(world, role, quest.mission_id) == COMPLETED
    contact = quest.turn_in_npc.area
    assert not scene.reaches_objective(current, contact)
    current = resume_hall_report(case, client, world, game, role, scene, COMPLETED)
    walk(case, client, (*route_to(scene, current, contact), contact.position))
    for result in (1, 0):
        client.send(12895, integer(1, quest.mission_id))
        assert case.reply(client, 12550) == {1: quest.mission_id, 2: result}
    assert mission_stage(world, role, quest.mission_id) == TURNED_IN
    assert mission_stage(world, role, 3405) == ACCEPTED
    finish_sacred_hall(case, client, world, game, role, scene, contact, moment)


def finish_sacred_hall(case, client, world, game, role, scene, contact, moment):
    """Report the final fight and finish the existing public follow-up."""
    opponent = next(actor for actor in scene.npcs if actor.data_id == 6617)
    next_spot = MissionArea(opponent.position, 0.65)
    walk(case, client, (*route_to(scene, contact.position, next_spot), next_spot.position))
    defeat(case, client, game, scene, 3405, moment)
    assert mission_stage(world, role, 3405) == COMPLETED
    client.send(12895, integer(1, 3405))
    assert case.reply(client, 12550) == {1: 3405, 2: 0}
    assert mission_stage(world, role, 3406) is None
    walk(case, client, (*route_to(scene, next_spot.position, contact), contact.position))
    for result in (1, 0):
        client.send(12895, integer(1, 3405))
        assert case.reply(client, 12550) == {1: 3405, 2: result}
    assert mission_stage(world, role, 3405) == TURNED_IN
    assert game.role("local", role)["scene_class"] == scene.class_id
    client.send(LEAVE_COPY_SCENE)
    public = game.scenes[scene.exit_to]
    assign(case, client, role, public.class_id)
    next_quest = game.missions[3406]
    giver = next_quest.npc.area
    walk(case, client, (*route_to(public, scene.exit_position, giver), giver.position))
    open_mission(case, client, next_quest.mission_id)
    assert mission_stage(world, role, next_quest.mission_id) == ACCEPTED
    area = next_quest.turn_in_npc.area
    recipient = next(
        actor
        for actor in public.npcs
        if actor.data_id == next_quest.turn_in_npc.data_id and public.reaches_objective(actor.position, area)
    )
    walk(case, client, (*route_to(public, giver.position, area), area.position))
    client.send(10254, integer(1, next_quest.mission_id) + integer(3, 3) + integer(4, recipient.server_id))
    case.barrier(client)
    client.send(12895, integer(1, next_quest.mission_id))
    assert case.reply(client, 12550) == {1: next_quest.mission_id, 2: 1}
    assert mission_stage(world, role, next_quest.mission_id) == TURNED_IN


def trial_move_points(scene, trail, origin, destination):
    """Provide an approved path around the authored hazard when a leg crosses one."""
    blocked = next((area for area in trail.hazards if area.blocks_move(origin, destination)), None)
    if blocked is None:
        return (destination,)
    x, y, z = blocked.position
    offset = 1.0 + blocked.radius
    for direction in (offset, -offset, 1.5 * offset, -1.5 * offset):
        xx, zz = (
            (x, z + direction)
            if abs(origin[0] - destination[0]) > abs(origin[2] - destination[2])
            else (x + direction, z)
        )
        surfaces = scene.ground.surfaces_at(xx, zz)
        if not surfaces and not trail.underwater:
            continue
        point = (xx, y if trail.underwater else min(surfaces, key=lambda value: abs(value - y)), zz)
        if (
            scene.accepts_move(origin, point)
            and scene.accepts_move(point, destination)
            and not blocked.blocks_move(origin, point)
            and not blocked.blocks_move(point, destination)
        ):
            return point, destination
    raise AssertionError(f"Trial has no checked detour in scene {scene.class_id}")


def traverse_trial(case, client, scene, trail, moment):
    """Perform each leg using a server-paced sample and a checked route around hazards."""
    for origin, destination in zip(trail.positions, trail.positions[1:]):
        approach = trial_move_points(scene, trail, origin, destination)
        first = tuple(start + (end - start) * 0.12 for start, end in zip(origin, approach[0], strict=True))
        walk(case, client, (first,))
        moment[0] += trail.seconds + 0.25
        walk(case, client, approach)


@pytest.mark.parametrize("key", [3221, 4251, 4799])
def test_mounted_trail_counts_only_real_movement(tmp_path, composed_cases, key):
    """Check paced following, a real stealth detour and a timed swimming route."""
    case = walk_fixture.ArrivalWalkTest()
    moment = [1000.0]
    with serve_profile(composed_cases, tmp_path / "trail.sqlite", fixture.ACCOUNTS, clock=lambda: moment[0]) as (
        world,
        game,
    ):
        role = create_role(case, world, game)
        quest = game.missions[key]
        entry = game.missions[3220] if key == 3221 else quest
        source = game.scenes[entry.scene_class]
        scene = game.scenes[quest.trail_scene]
        prepare_source(game, world, role, entry, entry.access.min_level)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, source.class_id)
            open_mission(case, client, entry.mission_id)
            if entry.arrival_scene is not None:
                client.send(11385, integer(1, entry.mission_id))
                assign(case, client, role, scene.class_id, instance=role)
            if key == 3221:
                assert mission_stage(world, role, entry.mission_id) == TURNED_IN
                open_mission(case, client, key)
            trail = quest.trail
            assert mission_stage(world, role, key) == ACCEPTED
            if trail.underwater:
                walk(case, client, ((172.73, 292.0, 184.44), (172.73, 293.55, 184.44), trail.positions[0]))
            origin, first = trail.positions[:2]
            early = tuple(start + (end - start) * 0.20 for start, end in zip(origin, first, strict=True))
            walk(case, client, (early, first))
            assert mission_stage(world, role, key) == ACCEPTED
            walk(case, client, (origin,))
            if trail.underwater:
                moment[0] += trail.maximum_seconds + 1
                walk(case, client, (early, origin))
            traverse_trial(case, client, scene, trail, moment)
            assert mission_stage(world, role, key) == TURNED_IN
            client.send(12895, integer(1, key))
            assert case.reply(client, 12550) == {1: key, 2: 0}


def defeat(case, client, game, scene, mission_id, moment, *, auto_return=False, defender_id=None):
    """Use mounted attacks until every eligible opponent is defeated."""
    targets = [
        (server_id, target)
        for (scene_id, server_id), target in game.combat_targets.items()
        if scene_id == scene.class_id
        and target.requires_mission == mission_id
        and (defender_id is None or server_id == defender_id)
    ]
    assert targets
    hits = [server_id for server_id, target in targets for _ in range((target.hp + 19) // 20)]
    with patch("pwm.game.global_game.time_ns", lambda: int(moment[0] * 1_000_000_000)):
        for index, server_id in enumerate(hits):
            client.send(12890, integer(1, 50101) + integer(2, server_id))
            if auto_return and index + 1 == len(hits):
                assert case.reply(client, 10954)[1] == scene.exit_to
                case.reply(client, 12507)
                client.send(10276, integer(1, 1))
            case.barrier(client)
            moment[0] += 1.1


@pytest.mark.parametrize("key", [2712, 2998, 2999, 3266, 4345])
def test_mounted_battles_require_actual_active_targets(tmp_path, composed_cases, key):
    """Settle authored battles including the grouped defenders of an arrival."""
    case = walk_fixture.ArrivalWalkTest()
    moment = [1000.0]
    with serve_profile(composed_cases, tmp_path / "battle.sqlite", fixture.ACCOUNTS, clock=lambda: moment[0]) as (
        world,
        game,
    ):
        role = create_role(case, world, game)
        quest = game.missions[key]
        entry = game.missions[4344] if key == 4345 else quest
        source = game.scenes[entry.scene_class]
        scene = game.scenes[
            entry.copy_scene.scene_class if entry.copy_scene else entry.arrival_scene or entry.scene_class
        ]
        level = entry.copy_scene.min_level if entry.copy_scene else entry.access.min_level if entry.access else 38
        prepare_source(game, world, role, entry, level)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, source.class_id)
            open_mission(case, client, entry.mission_id)
            if source != scene:
                client.send(11385, integer(1, entry.mission_id))
                assign(case, client, role, scene.class_id, instance=role)
            assert mission_stage(world, role, key) == ACCEPTED
            defeat(case, client, game, scene, key, moment, auto_return=quest.copy_scene is not None)
            if quest.turn_in_on_defeat:
                assert mission_stage(world, role, key) == TURNED_IN
            else:
                client.send(12895, integer(1, key))
                assert case.reply(client, 12550) == {1: key, 2: 1}
            assert mission_stage(world, role, key) == TURNED_IN


def test_mounted_appearance_report_requires_private_action_then_public_return(tmp_path, composed_cases):
    """Release the appearance at the public report only after the spring ritual."""
    case = walk_fixture.ArrivalWalkTest()
    moment = [1000.0]
    with serve_profile(composed_cases, tmp_path / "appearance.sqlite", fixture.ACCOUNTS, clock=lambda: moment[0]) as (
        world,
        game,
    ):
        role = create_role(case, world, game)
        entry, report = game.missions[3264], game.missions[3265]
        room = game.scenes[entry.arrival_scene]
        prepare_source(game, world, role, entry, entry.access.min_level)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, entry.scene_class)
            open_mission(case, client, entry.mission_id)
            client.send(11385, integer(1, entry.mission_id))
            serial = assign(case, client, role, room.class_id, jump=True, instance=role)
            checkpoint = entry.movement_checkpoint
            perform_jump(case, client, checkpoint.departure.position, checkpoint.landing.position, serial)
            client.send(11257, integer(1, report.mission_id))
            assert case.reply(client, 10482) == {2: 0}
            gate = report.area_prerequisite
            area = gate.areas[0]
            walk(case, client, (*route_to(room, checkpoint.landing.position, area, dry_only=True), area.position))
            client.send(12040, integer(1, gate.area_mission_id) + integer(2, 0) + integer(3, ACCEPTED))
            case.barrier(client)
            moment[0] += area.seconds + 0.25
            client.send(12040, integer(1, gate.area_mission_id) + integer(2, 0) + integer(3, 2))
            case.barrier(client)
            open_mission(case, client, report.mission_id)
            walk(case, client, (*route_to(room, area.position, report.action, dry_only=True), report.action.position))
            client.send(12895, integer(1, report.mission_id))
            assert case.reply(client, 12550) == {1: report.mission_id, 2: 0}
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, entry.scene_class)
            client.send(12895, integer(1, report.mission_id))
            assert case.reply(client, 12550) == {1: report.mission_id, 2: 1}
            assert mission_stage(world, role, report.mission_id) == TURNED_IN
