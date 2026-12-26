"""Validate live, timed contacts for the public capture objective."""

from dataclasses import replace
from functools import partial

import pytest
import test_global_game as fixture
from loopback_client import integer, position
from sqlalchemy import text
from test_mission_pickups import CITY, POINTS, PRIOR, SPAWN, flat_scene, profiles
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result, rewards, select

from pwm.db import missions
from pwm.game.global_game import MOVE, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
    parse_missions,
    validate_pickup_scene,
)

HUNT = 2484


def hunt():
    """Require two distinct flocks after an earlier conversation."""
    city = flat_scene()
    actors = [SceneNpc(301 + i, 8714 + i, point, 1, 0) for i, point in enumerate(POINTS)]
    prior = profiles(False)[0]
    targets = [
        {"server_id": actor.server_id, "data_id": actor.data_id, "position": list(actor.position)} for actor in actors
    ]
    objective = {
        "scene_class": CITY,
        "mission_id": HUNT,
        "prerequisite_id": PRIOR,
        "npc": prior["npc"],
        "action": {"capture": {"count": 2, "radius": 0.2, "seconds": 2, "actors": targets}},
        "experience": 7,
        "silver": 11,
    }
    return replace(city, npcs=city.npcs + tuple(actors)), [prior, objective]


@pytest.mark.parametrize("problem", ["repeated", "moved", "model", "count", "deadline", "private", "repeat"])
def test_capture_needs_distinct_static_targets_in_the_public_world(problem):
    """Reject ambiguous or inaccessible goals instead of creating impossible assignments."""
    scene, plan = hunt()
    capture = plan[-1]["action"]["capture"]
    actor = capture["actors"][0]
    if problem == "repeated":
        capture["actors"][1] = actor
    elif problem == "moved":
        actor["position"] = list(SPAWN)
    elif problem == "model":
        actor["data_id"] += 1
    elif problem == "count":
        capture["count"] = 4
    elif problem == "deadline":
        capture["seconds"] = 0
    elif problem == "private":
        scene = replace(scene, arrival_only=True, exit_to=92)
    elif problem == "repeat":
        plan[-1]["repeat_daily"] = True
    with pytest.raises(ValueError):
        validate_pickup_scene(parse_missions(plan)[HUNT], {CITY: scene})


def test_capture_requires_current_actor_and_fresh_hold_but_keeps_verified_flocks(tmp_path):
    """Reject early, stale, moved and duplicate holds and pay once for two distinct targets."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "capture.sqlite3"
    scene, plan = hunt()
    serve = partial(case.serve, scene, quest=plan, starting_stats=fixture.LAB_STARTING_STATS)
    now = [1000.0]

    def move(point):
        now[0] += 1
        client.send(MOVE, position(point))
        packets_through_heartbeat(client)

    def hold(state, slot=0):
        client.send(MISSION_STATE_REQUEST, integer(1, HUNT) + integer(2, slot) + integer(3, state))
        packets_through_heartbeat(client)

    def progress():
        with web.transaction() as connection:
            return missions.mission_stage(connection, role, HUNT), set(missions.pickup_receipts(connection, role, HUNT))

    with serve() as (web, game):
        web.clock = lambda: now[0]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Finder")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 0
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            move(POINTS[0])
            hold(missions.ACCEPTED)
            now[0] += 3
            hold(missions.COMPLETED)
            assert progress() == (None, set())
            move(SPAWN)
            assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, HUNT, MISSION_COMMIT_RESULT)[2] == 0
            start = rewards(web, game, role)
            hold(missions.ACCEPTED)
            move(POINTS[0])
            now[0] += 3
            hold(missions.COMPLETED)
            hold(missions.ACCEPTED, 1)
            now[0] += 3
            hold(missions.COMPLETED)
            hold(missions.ACCEPTED)
            now[0] += 1
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, set())
            move(POINTS[1])
            move(POINTS[0])
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, set())
            hold(missions.ACCEPTED)
            now[0] += 2
            hold(missions.COMPLETED)
            hold(missions.ACCEPTED)
            now[0] += 2
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, {301})
            move(POINTS[2])
            hold(missions.ACCEPTED)
    with serve() as (web, game):
        web.clock = lambda: now[0]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role, CITY)
            acknowledge(client)
            now[0] += 2
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, {301})
            with web.transaction(write=True) as db:
                db.execute(
                    text("""
                    CREATE TRIGGER reject_capture_completion BEFORE UPDATE OF stage ON global_missions
                    WHEN NEW.mission_id = 2484 AND NEW.stage = 2
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                )
            hold(missions.ACCEPTED)
            now[0] += 2
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, {301})
            with web.transaction(write=True) as db:
                db.execute(text("DROP TRIGGER reject_capture_completion"))
            hold(missions.ACCEPTED)
            now[0] += 2
            hold(missions.COMPLETED)
            assert progress() == (missions.COMPLETED, {301, 303})
            assert rewards(web, game, role) == start
            move(SPAWN)
            assert request_result(client, MISSION_COMMIT, HUNT, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, HUNT, MISSION_COMMIT_RESULT)[2] == 0
            assert rewards(web, game, role) == (start[0] + 7, start[1] + 11)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Second")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_ACCEPT, HUNT, MISSION_ACCEPT_RESULT)[2] == 1
            assert progress() == (missions.ACCEPTED, set())
            move(POINTS[0])
            hold(missions.ACCEPTED)
            now[0] += 2
            hold(missions.COMPLETED)
            assert progress() == (missions.ACCEPTED, {301})
