"""Verify that the native asynchronous duel settles only after a real fight."""

from dataclasses import replace
from unittest.mock import patch

import pytest
import test_global_game as fixture
from loopback_client import integer
from test_personal_copy_trials import CONTACT, ENTER_SCENE, PUBLIC, SKILL, START, TARGETS, fields, trial_profiles
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_SPECIAL_OPERATE,
)
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

LESSON = 642
ARENA = 56
OPPONENT = TARGETS[0][0]
LIST = 11116
OPPONENTS = 12790
CHALLENGE = 12972
RESULT = 10575


def send(client, opcode, *values):
    """Wait for the requested native action to pass its heartbeat barrier."""
    client.send(opcode, b"".join(integer(field, value) for field, value in enumerate(values, 1)))
    return packets_through_heartbeat(client)


def arena_profiles():
    """Keep the original combat interface and one separate asynchronous opponent."""
    source, arena, _, combat = trial_profiles()
    arena = replace(arena, class_id=ARENA, npcs=(arena.npcs[0],))
    lesson = {
        "mission_id": LESSON,
        "scene_class": PUBLIC,
        "prerequisite_id": None,
        "npc": {"data_id": CONTACT, "position": list(START), "radius": 0.2},
        "silver": 11,
        "action": {
            "copy_scene": {
                "scene_class": ARENA,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "defeat_targets": [OPPONENT],
                "return_position": list(START),
                "enter_on_accept": False,
                "encounter": {
                    "goal": "bout",
                    "seconds": 12,
                    "pulse_seconds": 2,
                    "damage": 1,
                    "opponent_name": "Sparring Veteran",
                    "opponent_profession": 1,
                },
            }
        },
    }
    combat["targets"] = [{"scene_class": ARENA, "server_id": OPPONENT, "hp": 10, "requires_mission": LESSON}]
    return source, arena, [lesson], combat


@pytest.mark.parametrize("win", [True, False])
def test_pinnacle_requires_native_challenge_and_fight(tmp_path, win):
    """Ignore early entry and idle expiry, then permit a fighting win or loss once."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "pinnacle-lesson.sqlite3"
    source, room, quests, combat = arena_profiles()
    clock = 200000
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock * 1_000_000_000)),
        case.serve(
            source, extra_scenes=(room,), quest=quests, combat=combat, starting_stats=fixture.LAB_STARTING_STATS
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        web.clock = lambda: clock
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "PinnacleTrial")
        case.read_scene(client, role)
        send(client, ENTER_SCENE_OK, 1)
        assert not fields(send(client, CHALLENGE, OPPONENT, 1), ENTER_SCENE)
        assert request_result(client, MISSION_ACCEPT, LESSON, MISSION_ACCEPT_RESULT)[2] == 1
        assert not fields(send(client, MISSION_SPECIAL_OPERATE, LESSON), ENTER_SCENE)
        assert not fields(send(client, CHALLENGE, OPPONENT + 1, 1), ENTER_SCENE)
        assert not fields(send(client, CHALLENGE, OPPONENT, 1, 1), ENTER_SCENE)
        (listed,) = [
            command_type(OPPONENTS).FromString(raw) for opcode, raw in send(client, LIST, 0) if opcode == OPPONENTS
        ]
        assert list(listed.f7) == [OPPONENT]

        assert fields(send(client, CHALLENGE, OPPONENT, 1), ENTER_SCENE)[0][1] == ARENA
        send(client, ENTER_SCENE_OK, 1)
        clock += 13
        game.service_actions()
        packets = packets_through_heartbeat(client)
        assert fields(packets, ENTER_SCENE)[0][1] == PUBLIC
        send(client, ENTER_SCENE_OK, 1)
        with web.transaction() as db:
            assert missions.mission_stage(db, role, LESSON) == missions.ACCEPTED

        assert fields(send(client, CHALLENGE, OPPONENT, 1), ENTER_SCENE)[0][1] == ARENA
        send(client, ENTER_SCENE_OK, 1)
        clock += 1
        assert fields(send(client, USE_SKILL, SKILL, OPPONENT), SHOW_DAMAGE)
        clock += 1
        if win:
            game.service_actions()
            packets = send(client, USE_SKILL, SKILL, OPPONENT)
        else:
            clock += 12
            game.service_actions()
            packets = packets_through_heartbeat(client)
        assert fields(packets, RESULT)[0][2] == int(not win)
        assert fields(packets, ENTER_SCENE)[0][1] == PUBLIC
        send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 0
