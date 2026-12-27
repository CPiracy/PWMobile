"""Run all authored F4 routes with mounted positions and native TCP actions."""

import os
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Career, Clock, fields
from acceptance_navigation import route_to
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_mission_movement_route import assign, prepare_source
from test_read_message_quest import packets_through_heartbeat
from test_route_cases_tcp import create_role, defeat, open_mission, traverse_trial, walk
from test_travel_passages_tcp import mission_stage

from pwm.db import missions as mission_store
from pwm.db import roles as role_store
from pwm.game.global_game import ENTER_SCENE, LEAVE_COPY_SCENE
from pwm.game.global_missions import ACCEPTED, COMPLETED, MISSION_STATE, TURNED_IN, WAIT_ENTER_COPY_SCENE, MissionArea

ROOTS = (4776, 2470, 3313, 4293, 4834, 815, 2381, 2393, 2465, 2812, 2834, 3302, 3399, 3480, 4137)


@pytest.fixture(scope="module")
def composed_trails():
    """Load the operator's complete authored F4 profile once."""
    selected = os.environ.get("PWM_TRAIL_CASE_PROFILE")
    if selected is None:
        pytest.skip("composed trail profile was not selected")
    with pytest.MonkeyPatch.context() as config:
        config.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def near(case, client, scene, start, area):
    """Walk to the exact checked center of an authored objective."""
    point = area.position
    steps = (point,) if scene.accepts_move(start, point) else (*route_to(scene, start, area), point)
    walk(case, client, steps)
    return point


def confirm_gate(case, client, world, role, gate, moment):
    """Complete one genuine timed native client action in its approved area."""
    target = gate.areas[0]
    client.send(12040, integer(1, gate.area_mission_id) + integer(2, 0) + integer(3, ACCEPTED))
    case.barrier(client)
    client.send(12040, integer(1, gate.area_mission_id) + integer(2, 0) + integer(3, COMPLETED))
    case.barrier(client)
    with world.transaction() as db:
        assert not mission_store.area_receipts(db, role, gate.area_mission_id)
    moment[0] += target.seconds + 0.25
    client.send(12040, integer(1, gate.area_mission_id) + integer(2, 0) + integer(3, COMPLETED))
    case.barrier(client)
    with world.transaction() as db:
        assert 0 in mission_store.area_receipts(db, role, gate.area_mission_id)


def commit(case, client, mission_id, *, result=1):
    """Turn in an earned interactive report using the ordinary native request."""
    client.send(12895, integer(1, mission_id))
    assert case.reply(client, 12550) == {1: mission_id, 2: result}


def run_trail(case, client, scene, quest, current, moment):
    """Reach the first checkpoint and finish every ordered leg."""
    start = MissionArea(quest.trail.positions[0], quest.trail.radius)
    if current != start.position:
        near(case, client, scene, current, start)
    traverse_trial(case, client, scene, quest.trail, moment)
    return quest.trail.positions[-1]


def reject_private_report_entry(case, client, mission_id):
    """Reject the requested arrival and a report attempted from the public map."""
    client.send(11385, integer(1, mission_id))
    assert not fields(packets_through_heartbeat(client), ENTER_SCENE)
    commit(case, client, mission_id, result=0)


def verify_carin_reentry(case, client, world, game, role, source, scene, root, report):
    """Check that the report's own prompt admits its owner only at the entrance."""
    entrance = root.npc.area
    outside = (entrance.position[0] + 1.5, *entrance.position[1:])
    assert not source.reaches_objective(outside, entrance)
    walk(case, client, (outside,))
    reject_private_report_entry(case, client, report.mission_id)
    walk(case, client, (entrance.position,))
    with case.connect(game, case.ticket(world, fixture.OTHER_KEY)[1]) as observer:
        case.take(observer, 10003)
        peer = case.create(observer, "CarinObserver", profession=1)
        assign(case, observer, peer, game.start_scenes.get(1, game.scene).class_id)
    with world.transaction(write=True) as db:
        role_store.save_stats(db, peer, level=root.access.min_level)
        assert role_store.update_role_position(db, "second", peer, entrance.position, source, source.ground_profile)
    with case.connect(game, case.ticket(world, fixture.OTHER_KEY)[1]) as observer:
        case.take(observer, 10003)
        observer.send(11271, integer(1, peer))
        case.reply(observer, 12354)
        assign(case, observer, peer, source.class_id)
        reject_private_report_entry(case, observer, report.mission_id)
        assert mission_stage(world, peer, report.mission_id) is None
        with world.transaction() as db:
            assert mission_store.mission_arrival(db, peer, root.mission_id) is None
    client.send(11385, integer(1, report.mission_id))
    ready = case.reply(client, MISSION_STATE)
    assert (ready[1], ready[3]) == (report.mission_id, COMPLETED)
    assign(case, client, role, scene.class_id, instance=role)


def later_stages(case, client, world, game, role, key, scene, source, current, moment, report_approach):
    """Settle the authored successor modes after an actual root trail."""
    if key == 4776:
        report, follow = game.missions[4777], game.missions[4778]
        assert mission_stage(world, role, report.mission_id) == COMPLETED
        if report_approach == "persisted":
            with world.transaction(write=True) as db:
                assert mission_store.advance(db, role, report.mission_id, COMPLETED, ACCEPTED)
        if report_approach in ("outside", "persisted"):
            client.send(LEAVE_COPY_SCENE)
            notice = case.reply(client, MISSION_STATE)
            assert (notice[1], notice[3]) == (report.mission_id, WAIT_ENTER_COPY_SCENE)
            assign(case, client, role, source.class_id)
            commit(case, client, report.mission_id, result=0)
            expected = ACCEPTED if report_approach == "persisted" else COMPLETED
            assert mission_stage(world, role, report.mission_id) == expected
            if report_approach == "outside":
                verify_carin_reentry(case, client, world, game, role, source, scene, game.missions[key], report)
            else:
                client.send(11385, integer(1, key))
                assign(case, client, role, scene.class_id, instance=role)
            current = scene.spawn
            assert mission_stage(world, role, report.mission_id) == COMPLETED
        if report_approach != "stationary":
            if report_approach == "far":
                current = (current[0] + 1.5, current[1], current[2])
                walk(case, client, (current,))
            assert not scene.reaches_objective(current, report.turn_in_npc.area)
            commit(case, client, report.mission_id, result=0)
            assert mission_stage(world, role, follow.mission_id) is None
            current = near(case, client, scene, current, report.turn_in_npc.area)
        commit(case, client, report.mission_id)
        commit(case, client, report.mission_id, result=0)
        assert mission_stage(world, role, report.mission_id) == TURNED_IN
        assert mission_stage(world, role, follow.mission_id) == ACCEPTED
        run_trail(case, client, scene, follow, current, moment)
        assert mission_stage(world, role, follow.mission_id) == TURNED_IN
        if report_approach == "outside":
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, source.class_id)
            reject_private_report_entry(case, client, report.mission_id)
    elif key == 2470:
        client.send(LEAVE_COPY_SCENE)
        assign(case, client, role, source.class_id)
        open_mission(case, client, 2471)
        client.send(11385, integer(1, 2471))
        assign(case, client, role, 338, instance=role)
        assert mission_stage(world, role, 2471) == TURNED_IN
    elif key == 3313:
        quest = game.missions[3315]
        client.send(11257, integer(1, quest.mission_id))
        assert case.reply(client, 10482) == {2: 0}
        current = near(case, client, scene, current, quest.area_prerequisite.areas[0])
        confirm_gate(case, client, world, role, quest.area_prerequisite, moment)
        open_mission(case, client, quest.mission_id)
        target = next(npc for npc in scene.npcs if npc.data_id == quest.loot.npc_data_id)
        near(case, client, scene, current, MissionArea(target.position, 0.8))
        defeat(case, client, game, scene, quest.mission_id, moment)
        assert mission_stage(world, role, quest.mission_id) == TURNED_IN
    elif key == 4293:
        quest = game.missions[4294]
        current = near(case, client, scene, current, quest.npc.area)
        open_mission(case, client, quest.mission_id)
        for area in quest.observe_sequence:
            current = near(case, client, scene, current, area)
            moment[0] += area.seconds + 0.25
            case.barrier(client)
        near(case, client, scene, current, quest.turn_in_npc.area)
        commit(case, client, quest.mission_id)
    elif key == 4834:
        quest = game.missions[4821]
        assert mission_stage(world, role, quest.mission_id) == ACCEPTED
        run_trail(case, client, scene, quest, current, moment)
        assert mission_stage(world, role, quest.mission_id) == TURNED_IN


def play_mounted_trail(tmp_path, profile, key, report_approach, *, on_public_return=None):
    """Complete an authored trail and optionally continue on the same public role."""
    case = walk_fixture.ArrivalWalkTest()
    moment = [1000.0]
    with serve_profile(profile, tmp_path / "trail.sqlite", fixture.ACCOUNTS, clock=lambda: moment[0]) as (
        world,
        game,
    ):
        role = create_role(case, world, game)
        quest = game.missions[key]
        entry = game.missions[2463] if key == 2465 else quest
        source, scene = game.scenes[entry.scene_class], game.scenes[quest.trail_scene]
        prepare_source(game, world, role, entry, entry.access.min_level if entry.access else 1)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, source.class_id)
            current = entry.npc.area.position
            gate = quest.area_prerequisite
            if gate is not None and not quest.area_after_entry:
                client.send(11257, integer(1, key))
                assert case.reply(client, 10482) == {2: 0}
                current = near(case, client, source, current, gate.areas[0])
                confirm_gate(case, client, world, role, gate, moment)
                current = near(case, client, source, current, entry.npc.area)
            open_mission(case, client, entry.mission_id)
            if key == 2465:
                client.send(12040, integer(1, 2463) + integer(2, 1) + integer(3, COMPLETED))
                case.barrier(client)
                with world.transaction() as db:
                    assert mission_store.selected_successor(db, role, 2463) == 2465
                    assert mission_store.mission_stage(db, role, 2464) is None
                if mission_stage(world, role, 2465) is None:
                    open_mission(case, client, 2465)
            if quest.arrival_scene is not None:
                client.send(11385, integer(1, key))
                assign(case, client, role, scene.class_id, instance=role)
                current = scene.spawn
            if gate is not None and quest.area_after_entry:
                assert mission_stage(world, role, key) == ACCEPTED
                current = near(case, client, scene, current, gate.areas[0])
                confirm_gate(case, client, world, role, gate, moment)
            assert mission_stage(world, role, key) == ACCEPTED
            current = run_trail(case, client, scene, quest, current, moment)
            assert mission_stage(world, role, key) == TURNED_IN
            later_stages(case, client, world, game, role, key, scene, source, current, moment, report_approach)
            if on_public_return is None:
                return
            if game.role("local", role)["scene_class"] != source.class_id:
                client.send(LEAVE_COPY_SCENE)
                assign(case, client, role, source.class_id)
            clock = Clock(moment[0])
            with (
                patch.object(world, "clock", clock),
                patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
            ):
                on_public_return(Career(game, client, clock, role, "local"))


@pytest.mark.parametrize(
    ("key", "report_approach"),
    [*((key, "stationary") for key in ROOTS), (4776, "far"), (4776, "outside"), (4776, "persisted")],
)
def test_mounted_trail_and_related_actions(tmp_path, composed_trails, key, report_approach):
    """Prove the movement, real client actions, admission ownership and ordinary rewards."""
    play_mounted_trail(tmp_path, composed_trails, key, report_approach)


def test_mounted_left_choice_keeps_existing_report_and_blocks_escape(tmp_path, composed_trails):
    """Select the earlier result and reject the incompatible escape route."""
    case = walk_fixture.ArrivalWalkTest()
    with serve_profile(composed_trails, tmp_path / "left.sqlite", fixture.ACCOUNTS) as (world, game):
        role = create_role(case, world, game)
        entry = game.missions[2463]
        prepare_source(game, world, role, entry, 1)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, entry.scene_class)
            open_mission(case, client, entry.mission_id)
            client.send(12040, integer(1, entry.mission_id) + integer(2, 0) + integer(3, COMPLETED))
            case.barrier(client)
            with world.transaction() as db:
                assert mission_store.selected_successor(db, role, entry.mission_id) == 2464
                assert mission_store.mission_stage(db, role, 2465) is None
            client.send(11257, integer(1, 2465))
            assert case.reply(client, 10482) == {2: 0}
            client.send(12040, integer(1, entry.mission_id) + integer(2, 1) + integer(3, COMPLETED))
            case.barrier(client)
            with world.transaction() as db:
                assert mission_store.selected_successor(db, role, entry.mission_id) == 2464
