"""Exercise automatic payments for verified captures and personal defeats."""

from dataclasses import replace

import pytest
import test_global_game as fixture
from acceptance_late_progression import fields
from loopback_client import integer, position
from sqlalchemy import text
from test_mission_captures import HUNT, hunt
from test_mission_pickups import CITY, POINTS, PRIOR, flat_scene, profiles
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result, rewards

from pwm.db import missions
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import MOVE, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
)

DEFEAT, DESTINATION, ENEMY = 2485, 720030, 720031


def test_last_distinct_capture_pays_once_and_failed_payment_preserves_earlier_evidence(tmp_path):
    """Retry the last real hold if its automatic turn-in could not be committed."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "capture-report.sqlite3"
    scene, plan = hunt()
    plan[0]["auto_accept_next"] = HUNT
    plan[1]["npc"] = None
    plan[1]["action"]["capture"]["auto_report"] = True
    now = [1000.0]
    with case.serve(scene, quest=plan, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        web.clock = lambda: now[0]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "RescueReport")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)

            def capture(point):
                """Move to a verified actor and perform a fresh native hold."""
                now[0] += 1
                client.send(MOVE, position(point))
                packets_through_heartbeat(client)
                payload = integer(1, HUNT) + integer(2, 0)
                client.send(MISSION_STATE_REQUEST, payload + integer(3, missions.ACCEPTED))
                packets_through_heartbeat(client)
                now[0] += 2
                client.send(MISSION_STATE_REQUEST, payload + integer(3, missions.COMPLETED))
                return packets_through_heartbeat(client)

            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            initial = rewards(web, game, role)
            assert not fields(capture(POINTS[0]), MISSION_COMMIT_RESULT)
            assert not fields(capture(POINTS[0]), MISSION_COMMIT_RESULT)
            with web.transaction(write=True) as db:
                db.execute(
                    text("""
                    CREATE TRIGGER reject_capture_payment BEFORE UPDATE OF stage ON global_missions
                    WHEN NEW.mission_id = 2484 AND NEW.stage = 3
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                )
            assert not fields(capture(POINTS[1]), MISSION_COMMIT_RESULT)
            with web.transaction(write=True) as db:
                assert missions.mission_stage(db, role, HUNT) == missions.ACCEPTED
                assert set(missions.pickup_receipts(db, role, HUNT)) == {301}
                db.execute(text("DROP TRIGGER reject_capture_payment"))
            assert rewards(web, game, role) == initial
            assert fields(capture(POINTS[1]), MISSION_COMMIT_RESULT) == [{1: HUNT, 2: 1}]
            assert not fields(capture(POINTS[2]), MISSION_COMMIT_RESULT)
            assert rewards(web, game, role) == (initial[0] + 7, initial[1] + 11)


def test_open_defeat_departs_only_with_its_actual_paid_victory(tmp_path):
    """Apply the ordinary destination in the same commit as the confirmed final kill."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "defeat-report.sqlite3"
    author = flat_scene()
    scene = replace(author, npcs=(*author.npcs, SceneNpc(ENEMY, ENEMY, POINTS[0], 1, 2)))
    destination = replace(author, class_id=DESTINATION, npcs=())
    prior = profiles(False)[0] | {"auto_accept_next": DEFEAT}
    fight = {
        "mission_id": DEFEAT,
        "scene_class": CITY,
        "npc": None,
        "prerequisite_id": PRIOR,
        "silver": 11,
        "enter_scene_on_turn_in": DESTINATION,
        "action": {
            "loot": {
                "npc_data_id": ENEMY,
                "count": 1,
                "per_defeat": 1,
                "personal_targets": True,
                "auto_report": True,
            }
        },
    }
    combat = {
        "attacks": [{"profession": 1, "skill_id": 42001, "min_level": 1, "damage": 5, "radius": 4.0, "cooldown_ms": 1}],
        "targets": [{"scene_class": CITY, "server_id": ENEMY, "hp": 5, "requires_mission": DEFEAT, "experience": 0}],
    }
    with case.serve(
        scene,
        extra_scenes=(destination,),
        quest=[prior, fight],
        combat=combat,
        starting_stats=fixture.LAB_STARTING_STATS,
    ) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "DefeatReport")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY))
            assert not fields(packets_through_heartbeat(client), 10954)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, DEFEAT, MISSION_COMMIT_RESULT)[2] == 0
            before = rewards(web, game, role)
            client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY))
            packets = packets_through_heartbeat(client)
            assert fields(packets, MISSION_COMMIT_RESULT) == [{1: DEFEAT, 2: 1}]
            assert fields(packets, 10954)[0][1] == DESTINATION
            assert rewards(web, game, role) == (before[0], before[1] + 11)


@pytest.mark.parametrize("auto_report", [True, False])
def test_private_capture_requires_admission_then_the_exact_actor(tmp_path, auto_report):
    """Keep the preliminary pickup and the real quarry distinct across two scenes."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "private-capture.sqlite3"
    source = flat_scene()
    private = replace(
        source,
        class_id=DESTINATION,
        arrival_only=True,
        exit_to=CITY,
        npcs=(
            SceneNpc(ENEMY, ENEMY, POINTS[0], 1, 1),
            SceneNpc(ENEMY + 1, ENEMY + 1, POINTS[1], 1, 1),
            SceneNpc(ENEMY + 2, ENEMY + 2, POINTS[2], 1, 1),
        ),
    )
    plan = profiles(False)
    lead, capture = plan
    capture["action"] = {
        "arrival_scene": DESTINATION,
        "capture": {
            "count": 1,
            "seconds": 2,
            "radius": 0.2,
            "auto_report": auto_report,
            "actors": [{"server_id": ENEMY, "data_id": ENEMY, "position": list(POINTS[0])}],
        },
    }
    if auto_report:
        del capture["turn_in_npc"]
    else:
        capture["turn_in_npc"] = {
            "scene_class": DESTINATION,
            "data_id": ENEMY + 2,
            "position": list(POINTS[2]),
            "radius": 0.2,
        }
    step = capture["pickup_prerequisite"]
    step["targets"] = step["targets"][:1]
    now = [1000.0]
    with case.serve(source, extra_scenes=(private,), quest=plan, starting_stats=fixture.LAB_STARTING_STATS) as (
        web,
        game,
    ):
        web.clock = lambda: now[0]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "PrivateQuarry")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)

            def pickup(key, point):
                """Move to a specimen or collection point, then perform its timed native action."""
                now[0] += 1
                client.send(MOVE, position(point))
                packets_through_heartbeat(client)
                payload = integer(1, key) + integer(2, 0)
                client.send(MISSION_STATE_REQUEST, payload + integer(3, missions.ACCEPTED))
                packets_through_heartbeat(client)
                now[0] += 2
                client.send(MISSION_STATE_REQUEST, payload + integer(3, missions.COMPLETED))
                return packets_through_heartbeat(client)

            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            initial = rewards(web, game, role)
            key = capture["mission_id"]
            client.send(MOVE, position(tuple(capture["npc"]["position"])))
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 0
            pickup(step["pickup_mission_id"], POINTS[0])
            client.send(MOVE, position(tuple(capture["npc"]["position"])))
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
            assert not fields(pickup(key, POINTS[0]), MISSION_COMMIT_RESULT)
            client.send(MOVE, position(tuple(capture["npc"]["position"])))
            packets_through_heartbeat(client)
            client.send(11385, integer(1, key))
            assert fields(packets_through_heartbeat(client), 10954)[0][1] == DESTINATION
            acknowledge(client)
            assert not fields(pickup(key, POINTS[1]), MISSION_COMMIT_RESULT)
            assert rewards(web, game, role) == initial
            paid = fields(pickup(key, POINTS[0]), MISSION_COMMIT_RESULT)
            if auto_report:
                assert paid == [{1: key, 2: 1}]
            else:
                assert not paid
                assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
                client.send(MOVE, position(POINTS[2]))
                packets_through_heartbeat(client)
                assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
            assert rewards(web, game, role) == (initial[0], initial[1] + 11)
