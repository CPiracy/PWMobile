"""Verify that native local matches require attendance and real gameplay."""

from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
from loopback_client import integer, position
from pwm.db import activity_matches, missions, roles
from pwm.game.global_game import ENTER_SCENE_OK, LEAVE_COPY_SCENE, MOVE, GlobalGameServer, SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT
from test_personal_copy_trials import (
    ARRIVAL,
    CONTACT,
    ENTER_SCENE,
    PUBLIC,
    START,
    TARGET_POSITIONS,
    fields,
    trial_profiles,
)
from test_read_message_quest import packets_through_heartbeat, request_result

LESSON = 8161
ROOM = 518
BRIEFING = 8160
FLAG = 8001
LIST = 11311
SIGNUP = 11400
MATCH = 11228
ENTER = 12446
FLAG_OP = 10308
RESULT = 10398


def send(client, opcode, *values):
    """Wait for a specific request and its asynchronous notices."""
    client.send(opcode, b"".join(integer(field, value) for field, value in enumerate(values, 1)))
    return packets_through_heartbeat(client)


def arena_profiles():
    """Mount a compact grounded arena and one native flag objective."""
    source, arena, _, _ = trial_profiles()
    arena = replace(
        arena,
        class_id=ROOM,
        personal_copy=False,
        npcs=(SceneNpc(FLAG, CONTACT, ARRIVAL, 1, 1),),
    )
    lesson = {
        "mission_id": LESSON,
        "scene_class": PUBLIC,
        "prerequisite_id": None,
        "npc": {"data_id": CONTACT, "position": list(START), "radius": 0.3},
        "silver": 11,
        "action": {
            "activity_match": {
                "kind": "heavenfall_war",
                "scene_class": ROOM,
                "players": 2,
                "duration_seconds": 30,
                "briefing": BRIEFING,
                "flag_actor": FLAG,
                "capture_seconds": 3,
                "target_score": 2,
                "spawn_points": [list(START), list(TARGET_POSITIONS[-1])],
                "strike_radius": 0.35,
            }
        },
    }
    return source, arena, [lesson]


def test_native_flag_round_credits_contestants_and_requires_the_briefing(tmp_path):
    """Reject missing training and instant capture, then settle an honestly played round."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "heavenfall-war.sqlite3"
    source, room, quests = arena_profiles()
    clock = 200000
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock * 1_000_000_000)),
        case.serve(
            source,
            extra_scenes=(room,),
            quest=quests,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        ExitStack() as stack,
    ):
        web.clock = lambda: clock
        clients, players, signup_replies = [], [], []
        for account, key in fixture.ACCOUNTS.items():
            client = stack.enter_context(case.connect(game, case.ticket(web, key)[1]))
            clients.append(client)
            case.take(client, LOGIN_RESULT)
            role = case.create(client, f"Flag{account}")
            players.append(role)
            case.read_scene(client, role)
            send(client, ENTER_SCENE_OK, 1)
            with web.transaction(write=True) as db:
                roles.save_role_progression(db, dict(roles.owned_role(db, account, role), level=30))
            assert request_result(client, MISSION_ACCEPT, LESSON, MISSION_ACCEPT_RESULT)[2] == 0
            assert fields(send(client, LIST), 12243)
            with web.transaction() as db:
                assert activity_matches.briefing_seen(db, role, BRIEFING)
            assert request_result(client, MISSION_ACCEPT, LESSON, MISSION_ACCEPT_RESULT)[2] == 1
            assert not fields(send(client, ENTER, 1, ROOM, 1, 1, 1), ENTER_SCENE)
            signup_replies.append(send(client, SIGNUP, 1))
        assignments = [
            fields(prior + packets_through_heartbeat(client), MATCH)
            for client, prior in zip(clients, signup_replies, strict=True)
        ]
        for index, (client, match) in enumerate(zip(clients, assignments, strict=True)):
            (entry,) = match
            assert (
                fields(send(client, ENTER, entry[5], entry[1], entry[2], entry[3], entry[4]), ENTER_SCENE)[0][1] == ROOM
            )
            if index == 0:
                send(client, ENTER_SCENE_OK, 1)
        instance = assignments[0][0][2]
        assert instance == assignments[1][0][2]
        first, second = clients
        send(first, FLAG_OP, 1, 101)
        with web.transaction() as db:
            waiting = activity_matches.match(db, instance)
            assert waiting["ready_at"] is None and waiting["channel_role"] is None
        send(second, ENTER_SCENE_OK, 1)
        clock += 3
        first.send(MOVE, position(ARRIVAL))
        packets_through_heartbeat(first)
        send(first, FLAG_OP, 1, 101)
        send(first, FLAG_OP, 1, 103)
        with web.transaction() as db:
            assert activity_matches.match(db, instance)["score_a"] == 0
        for index, (client, base) in enumerate(((first, START), (second, TARGET_POSITIONS[-1]), (first, START))):
            clock += 1
            client.send(MOVE, position(ARRIVAL))
            packets_through_heartbeat(client)
            send(client, FLAG_OP, 1, 101)
            clock += 4
            send(client, FLAG_OP, 1, 103)
            with web.transaction() as db:
                running = activity_matches.match(db, instance)
                assert running["flag_owner"] == players[index % 2]
                assert running["score_a"] + running["score_b"] == index
            clock += 1
            client.send(MOVE, position(base))
            packets_through_heartbeat(client)
        with web.transaction() as db:
            assert activity_matches.match(db, instance)["result"] == 1
            assert all(missions.mission_stage(db, role, LESSON) == missions.COMPLETED for role in players)
        for client in clients:
            assert fields(send(client, LEAVE_COPY_SCENE), ENTER_SCENE)[0][1] == PUBLIC
            send(client, ENTER_SCENE_OK, 1)
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 0
