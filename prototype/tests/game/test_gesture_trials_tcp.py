"""Exercise the five physical gesture objectives on the composed public map."""

import os
from contextlib import contextmanager

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_navigation import route_to
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.db import missions, roles
from pwm.game.global_game import SINGLE_INTERACT, SINGLE_INTERACT_RESULT
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_STATE_REQUEST

CHAIN = (2747, 2748, 2749, 2750, 2751)
GESTURES = (6, 5, 3, 1, 15)


@contextmanager
def connect(case, game, web, role, scene):
    """Sign in and select the known character at its checked scene."""
    with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.reply(client, 12354)
        case.assignment(client, role, scene)
        yield client


def walk(case, game, client, role, area):
    """Move over the mounted POLE and verify the persisted interaction position."""
    current = game.role("local", role)
    scene = game.scenes[current["scene_class"]]
    origin = tuple(current[axis] for axis in "xyz")
    for step in route_to(scene, origin, area, dry_only=True):
        client.send(13032, position(step))
        case.barrier(client)
    current = game.role("local", role)
    assert scene.reaches_objective(tuple(current[axis] for axis in "xyz"), area, inclusive=False)


def test_composed_gestures_resume_after_restart(tmp_path, monkeypatch):
    """Issue real rewards once and retain the accepted next gesture across restart."""
    if (paths := os.environ.get("PWM_GESTURE_TRIAL_PROFILE")) is None:
        pytest.skip("composed gesture trial profile was not selected")
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", paths)
    world = load_profile()
    database = tmp_path / "gestures.sqlite3"
    case = walk_fixture.ArrivalWalkTest()

    def state(web, role, key):
        with web.transaction() as connection:
            return missions.mission_stage(connection, role, key)

    def perform(client, gesture, role):
        client.send(SINGLE_INTERACT, integer(1, gesture))
        assert case.reply(client, SINGLE_INTERACT_RESULT) == {1: gesture, 2: role}

    with serve_profile(world, database, fixture.ACCOUNTS) as (web, game):
        source = game.missions[2746]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "MountedGestures", profession=1)
            case.assignment(client, role, game.start_scenes.get(1, game.scene).class_id)
        town = game.scenes[source.scene_class]
        with web.transaction(write=True) as connection:
            assert roles.update_role_position(
                connection, "local", role, source.npc.area.position, town, town.ground_profile
            )
        with connect(case, game, web, role, town.class_id) as client:
            client.send(MISSION_ACCEPT, integer(1, source.mission_id))
            assert case.reply(client, 10482)[2] == 1
            walk(case, game, client, role, source.action)
            walk(case, game, client, role, source.turn_in_npc.area)
            client.send(MISSION_COMMIT, integer(1, source.mission_id))
            assert case.reply(client, 12550) == {1: source.mission_id, 2: 1}
            client.send(SINGLE_INTERACT, integer(1, GESTURES[0]))
            case.barrier(client)
            assert state(web, role, CHAIN[0]) == missions.ACCEPTED

        scene = game.scenes[93]
        with web.transaction(write=True) as connection:
            assert roles.update_role_position(connection, "local", role, scene.spawn, scene, scene.ground_profile)
        with connect(case, game, web, role, scene.class_id) as client:
            client.send(SINGLE_INTERACT, integer(1, GESTURES[0]))
            case.barrier(client)
            assert state(web, role, CHAIN[0]) == missions.ACCEPTED
            walk(case, game, client, role, game.missions[CHAIN[0]].action)
            client.send(SINGLE_INTERACT, integer(1, GESTURES[1]))
            client.send(MISSION_STATE_REQUEST, integer(1, CHAIN[0]) + integer(2, 0) + integer(3, 2))
            case.barrier(client)
            assert state(web, role, CHAIN[0]) == missions.ACCEPTED
            for key, gesture in zip(CHAIN[:2], GESTURES[:2], strict=True):
                perform(client, gesture, role)
                assert state(web, role, key) == missions.TURNED_IN

    with serve_profile(world, database, fixture.ACCOUNTS) as (web, game):
        other = game.create_role("local", "OtherGestureRole", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[93]
        with web.transaction(write=True) as connection:
            assert roles.update_role_position(
                connection, "local", other, game.missions[CHAIN[2]].action.position, scene, scene.ground_profile
            )
        with connect(case, game, web, other, scene.class_id) as client:
            client.send(SINGLE_INTERACT, integer(1, GESTURES[2]))
            case.barrier(client)
            assert state(web, other, CHAIN[2]) is None
        with connect(case, game, web, role, scene.class_id) as client:
            client.send(SINGLE_INTERACT, integer(1, GESTURES[1]))
            client.send(SINGLE_INTERACT, integer(1, GESTURES[3]))
            case.barrier(client)
            assert state(web, role, CHAIN[2]) == missions.ACCEPTED
            for key, gesture in zip(CHAIN[2:], GESTURES[2:], strict=True):
                perform(client, gesture, role)
                assert state(web, role, key) == (missions.COMPLETED if key == CHAIN[-1] else missions.TURNED_IN)
            last = game.missions[CHAIN[-1]]
            walk(case, game, client, role, last.turn_in_npc.area)
            client.send(MISSION_COMMIT, integer(1, last.mission_id))
            assert case.reply(client, 12550) == {1: last.mission_id, 2: 1}
            client.send(MISSION_COMMIT, integer(1, last.mission_id))
            case.barrier(client)
            assert state(web, role, last.mission_id) == missions.TURNED_IN
