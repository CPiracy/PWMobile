"""Require a genuine ten-step Paperclip settlement for the training report."""

import test_global_game as fixture
from listeners import running_listeners
from loopback_client import position
from test_mission_trade import POINTS, serve
from test_mission_trade import cycle as cycle
from test_mission_trade import inputs as inputs
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result

from pwm.config.models import Settings
from pwm.db import missions
from pwm.game.global_game import MOVE
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

LESSON = 7321
QUEST = dict(
    mission_id=LESSON,
    scene_class=4,
    prerequisite_id=None,
    npc={"data_id": 500, "position": list(POINTS[0]), "radius": 0.25},
    action={"character_objective": {"kind": "finish_trade_cycle", "target": 10}},
)


def test_paperclip_lesson_waits_for_the_tenth_paid_delivery(tmp_path, cycle):
    """Perform the whole native rotation and allow the ordinary report once afterward."""
    case = fixture.GlobalGameTest()
    with serve(tmp_path / "paperclip-training.sqlite3", cycle, settings=Settings(), quest=[QUEST]) as office:
        game = office.game
        game.world.game = game
        game.send_mask = fixture.SERVER_MASK
        with running_listeners(game.world, game), case.connect(game, case.ticket(game.world, "x" * 32)[1]) as client:
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "PracticeCourier")
            case.read_scene(client, role, class_id=4, config={587: 0, 2147: 1})
            acknowledge(client)
            variant = cycle.variants[0]
            assert request_result(client, MISSION_ACCEPT, LESSON, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 0
            assert request_result(client, MISSION_ACCEPT, variant.root_mission_id, MISSION_ACCEPT_RESULT)[2] == 1
            current = 0
            for index, step in enumerate(variant.steps):
                destination = POINTS.index(tuple(step.recipient.position))
                direction = 1 if destination > current else -1
                for point in range(current + direction, destination + direction, direction):
                    client.send(MOVE, position(POINTS[point]))
                    packets_through_heartbeat(client)
                current = destination
                assert request_result(client, MISSION_COMMIT, step.mission_id, MISSION_COMMIT_RESULT)[2] == 1
                with game.world.transaction() as db:
                    assert missions.mission_stage(db, role, LESSON) == (
                        missions.ACCEPTED if index < 9 else missions.COMPLETED
                    )
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 0
