"""Preserve a separately reportable result for each swimming race."""

import os

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from test_gesture_trials_tcp import connect
from test_mission_movement_route import assign, prepare_source

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_SPECIAL_OPERATE, parse_mission


def race_profile(mission, room, predecessor, minimum_level):
    """Describe a checked private course with its own manual public report."""
    return {
        "mission_id": mission,
        "scene_class": 4,
        "npc": {"position": [0.25, 6, 0.25], "radius": 0.3, "data_id": 8023},
        "turn_in_npc": {"position": [0.25, 6, 0.75], "radius": 0.3, "data_id": 8023},
        "prerequisite_id": predecessor,
        "action": {"arrival_scene": room},
        "trail": {
            "mode": "swim",
            "positions": [[0.25, 4, 0.25], [2.25, 4, 0.25], [4.25, 4, 0.25]],
            "radius": 0.3,
            "seconds": 1,
            "maximum_seconds": 18,
            "manual_report": True,
        },
        "access": {"min_level": minimum_level},
    }


@pytest.mark.parametrize(
    ("mission", "room", "predecessor", "minimum_level"),
    [(2752, 253, None, 59), (2753, 254, 2752, 1)],
)
def test_swim_race_keeps_an_independent_hand_in(mission, room, predecessor, minimum_level):
    """Both races keep their exact entrance, prerequisite and public turn-in contact."""
    quest = parse_mission(race_profile(mission, room, predecessor, minimum_level), None)
    assert quest.arrival_scene == room
    assert quest.trail.manual_report
    assert quest.turn_in_npc.area.position == (0.25, 6, 0.75)
    assert quest.prerequisite_id == predecessor
    assert quest.access.min_level == minimum_level


@pytest.mark.parametrize(
    "changes",
    [
        {"turn_in_on_return": True},
        {"turn_in_npc": {"data_id": 8023, "position": [0.25, 6, 0.75], "radius": 0.3, "scene_class": 6}},
    ],
)
def test_swim_report_requires_a_manual_contact_in_the_source_scene(changes):
    """A return receipt cannot be taken automatically or in another scene."""
    with pytest.raises(ValueError):
        parse_mission(race_profile(2753, 254, 2752, 1) | changes, None)


def test_mounted_swim_races_expire_and_restore_the_completed_result(tmp_path, monkeypatch):
    """A full timed swim precedes each public report, even across a restart."""
    if (paths := os.environ.get("PWM_SWIM_TRIAL_PROFILE")) is None:
        pytest.skip("composed swimming trial profile was not selected")
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", paths)
    world = load_profile()
    database = tmp_path / "swim.sqlite3"
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)

    def send_move(client, point, seconds=0.0):
        clock.value += seconds
        client.send(13032, position(point))
        case.barrier(client)

    def stage(web, role, key):
        with web.transaction() as connection:
            return missions.mission_stage(connection, role, key)

    def progress(web, role, key):
        with web.transaction() as connection:
            return missions.active_objective_count(connection, role, key)

    def start(client, game, role, key):
        mission = game.missions[key]
        client.send(MISSION_ACCEPT, integer(1, key))
        assert case.reply(client, 10482)[2] == 1
        client.send(MISSION_SPECIAL_OPERATE, integer(1, key))
        assign(case, client, role, mission.arrival_scene, instance=role)
        return mission.trail

    with serve_profile(world, database, fixture.ACCOUNTS, clock=clock) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "MountedSwimmer", profession=1)
            case.assignment(client, role, game.start_scenes.get(1, game.scene).class_id)
        prepare_source(game, web, role, game.missions[2752], 58)
        with connect(case, game, web, role, 4) as client:
            client.send(MISSION_ACCEPT, integer(1, 2752))
            assert case.reply(client, 10482) == {2: 0}
            with web.transaction(write=True) as connection:
                roles.save_stats(connection, role, level=59)
            trail = start(client, game, role, 2752)
            send_move(client, trail.positions[-1])
            assert progress(web, role, 2752) == 0
            send_move(client, trail.positions[0])
            send_move(client, trail.positions[1], trail.seconds + 0.1)
            assert progress(web, role, 2752) == 1
            send_move(client, trail.positions[2], trail.maximum_seconds + 0.1)
            assert progress(web, role, 2752) == 0
            send_move(client, trail.positions[0])
            for point in trail.positions[1:]:
                send_move(client, point, trail.seconds + 0.1)
            assert stage(web, role, 2752) == missions.COMPLETED
            assert stage(web, role, 2753) is None

    with serve_profile(world, database, fixture.ACCOUNTS, clock=clock) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, 253, instance=role)
            client.send(MISSION_COMMIT, integer(1, 2752))
            case.barrier(client)
            assert stage(web, role, 2752) == missions.COMPLETED
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, 4)
            client.send(MISSION_COMMIT, integer(1, 2752))
            assert case.reply(client, 12550) == {1: 2752, 2: 1}
            trail = start(client, game, role, 2753)
            send_move(client, trail.positions[1])
            send_move(client, trail.positions[0])
            for point in trail.positions[1:]:
                send_move(client, point, trail.seconds + 0.1)
            assert stage(web, role, 2753) == missions.COMPLETED
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, 4)
            client.send(MISSION_COMMIT, integer(1, 2753))
            assert case.reply(client, 12550) == {1: 2753, 2: 1}
            assert stage(web, role, 2753) == missions.TURNED_IN
