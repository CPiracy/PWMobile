"""Require a native gesture before the rest of a checked copy performance."""

from dataclasses import replace

import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_scene_events import CONTACT, POINT, SCENE, SOURCE, STATION

from pwm.db import missions
from pwm.game.global_game import SINGLE_INTERACT, SINGLE_INTERACT_RESULT
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_STATE_REQUEST

PERFORMANCE, WITNESS, ROOM = 4145, 4146, 447
SECOND = (1.75, 6, 0.25)


def test_native_copy_performance_publishes_rewards_and_the_next_witness_once():
    """Only the live gesture and final grounded station settle a personal performance."""
    rules = [
        {
            "mission_id": PERFORMANCE,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "action": {
                "copy_scene": {
                    "scene_class": ROOM,
                    "profession": 1,
                    "min_level": 1,
                    "excluded_missions": [],
                    "return_position": list(POINT),
                    "auto_report_events": True,
                    "events": [
                        {"interaction": {"position": list(STATION), "radius": 0.24}, "gesture": 15},
                        {"interaction": {"position": list(SECOND), "radius": 0.24}},
                    ],
                },
            },
            "auto_accept_next": WITNESS,
            "silver": 11,
        },
        {
            "mission_id": WITNESS,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "turn_in_npc": CONTACT,
            "action": {
                "observe_sequence": [
                    {"position": list(STATION), "radius": 0.24, "seconds": 2},
                    {"position": list(SECOND), "radius": 0.24, "seconds": 5},
                ]
            },
        },
    ]
    private = replace(SCENE, class_id=ROOM, environment_id=1, exit_to=SOURCE, personal_copy=True, npcs=())
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    case.setUp()
    try:
        with case.serve(SCENE, extra_scenes=(private,), quest=rules, starting_stats=fixture.LAB_STARTING_STATS) as (
            web,
            game,
        ):
            role = case.role(game, "CopyGesture")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)
                client.send(MISSION_ACCEPT, integer(1, PERFORMANCE))
                case.take(client, 10482)
                case.open(client, role, ROOM)

                proof = integer(1, PERFORMANCE) + integer(2, 0) + integer(3, 2)
                client.send(SINGLE_INTERACT, integer(1, 15))
                client.send(13032, position(STATION))
                client.send(MISSION_STATE_REQUEST, proof)
                client.send(SINGLE_INTERACT, integer(1, 1))
                client.send(13032, position(SECOND))
                client.send(MISSION_STATE_REQUEST, proof)
                sender.barrier(client)
                assert case.stage(game, role, PERFORMANCE) == missions.ACCEPTED
                assert case.stage(game, role, WITNESS) is None

                client.send(13032, position(STATION))
                client.send(SINGLE_INTERACT, integer(1, 15))
                assert sender.reply(client, SINGLE_INTERACT_RESULT) == {1: 15, 2: role}
                client.send(13032, position(SECOND))
                client.send(MISSION_STATE_REQUEST, proof)
                case.open(client, role, SOURCE)
                client.send(MISSION_COMMIT, integer(1, PERFORMANCE))
                sender.barrier(client)
                assert case.stage(game, role, PERFORMANCE) == missions.TURNED_IN
                assert case.stage(game, role, WITNESS) == missions.ACCEPTED
    finally:
        case.doCleanups()
