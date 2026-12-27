"""Verify that native local matches require attendance and real gameplay."""

from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
from acceptance_late_progression import Clock
from loopback_client import integer, position
from test_growth_circle import ACCOUNTS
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

from pwm.db import activity_matches, guild, missions, roles
from pwm.game import global_activity_matches as native
from pwm.game import global_activity_play as play
from pwm.game.global_game import ENTER_SCENE_OK, LEAVE_COPY_SCENE, MOVE, GlobalGameServer, SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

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
VOID, WOLF = 8149, 4645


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


def enter_players(case, stack, web, game):
    """Create distinct roles through their own fixtures and acknowledge the public scene."""
    players = {}
    for account, credential in ACCOUNTS.items():
        client = stack.enter_context(case.connect(game, case.ticket(web, credential)[1]))
        case.take(client, LOGIN_RESULT)
        role = case.create(client, f"Activity{account}")
        case.read_scene(client, role)
        send(client, ENTER_SCENE_OK, 1)
        players[account] = client, role
    return players


def score_round(web, contestants, instance, clock):
    """Drive both sides through real capture and return requests.

    Args:
        web: Test world with the shared controllable clock.
        contestants: Two active clients and their respective role identifiers.
        instance: Unique database match identifier.
        clock: Mutable monotonic test time in seconds.
    """
    for index, (client, role, base) in enumerate(
        ((*contestants[0], START), (*contestants[1], TARGET_POSITIONS[-1]), (*contestants[0], START))
    ):
        clock.value += 1
        client.send(MOVE, position(ARRIVAL))
        packets_through_heartbeat(client)
        send(client, FLAG_OP, 1, 101)
        clock.value += 4
        send(client, FLAG_OP, 1, 103)
        with web.transaction() as db:
            running = activity_matches.match(db, instance)
            assert running["flag_owner"] == role
            assert running["score_a"] + running["score_b"] == index
        clock.value += 1
        client.send(MOVE, position(base))
        packets_through_heartbeat(client)


def test_native_flag_round_credits_contestants_and_requires_the_briefing(tmp_path):
    """Reject missing training and instant capture, then settle an honestly played round."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "heavenfall-war.sqlite3"
    source, room, quests = arena_profiles()
    clock = Clock(200000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        case.serve(
            source,
            extra_scenes=(room,),
            quest=quests,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        ExitStack() as stack,
    ):
        web.clock = lambda: clock.value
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
            if not signup_replies:
                send(client, SIGNUP, 1)
                assert fields(send(client, native.CANCEL, 1), native.CANCEL_INFO) == [{1: 1, 2: 1, 3: 0}]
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
        clock.value += 3
        first.send(MOVE, position(ARRIVAL))
        packets_through_heartbeat(first)
        send(first, FLAG_OP, 1, 101)
        send(first, FLAG_OP, 1, 103)
        with web.transaction() as db:
            assert activity_matches.match(db, instance)["score_a"] == 0
        score_round(web, list(zip(clients, players, strict=True)), instance, clock)
        with web.transaction() as db:
            assert activity_matches.match(db, instance)["result"] == 1
            assert all(missions.mission_stage(db, role, LESSON) == missions.COMPLETED for role in players)
        for client in clients:
            replies = send(client, native.LEAVE, 1) if client is first else send(client, LEAVE_COPY_SCENE)
            assert fields(replies, ENTER_SCENE)[0][1] == PUBLIC
            send(client, ENTER_SCENE_OK, 1)
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LESSON, MISSION_COMMIT_RESULT)[2] == 0


def test_void_war_native_lobby_and_ticket_keep_allied_guilds_together(tmp_path):
    """Bind the native lobby and match tickets to active, opposing coalitions."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "void-war.sqlite3"
    source, arena, quests = arena_profiles()
    lobby = replace(source, class_id=534, npcs=(), exit_to=PUBLIC)
    quest = quests[0]
    quest["mission_id"] = VOID
    rule = quest["action"]["activity_match"]
    rule.update(kind="void_war", lobby_scene=lobby.class_id)
    del rule["briefing"]
    clock = Clock(200000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        case.serve(
            source,
            extra_scenes=(arena, lobby),
            quest=quests,
            accounts=ACCOUNTS,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        ExitStack() as stack,
    ):
        web.clock = lambda: clock.value
        players = enter_players(case, stack, web, game)
        first, ally, rival, _ = players.values()
        assert not fields(send(first[0], native.VOID_LOBBY), ENTER_SCENE)
        assert request_result(first[0], MISSION_ACCEPT, VOID, MISSION_ACCEPT_RESULT)[2] == 0
        with web.transaction(write=True) as db:
            ids = []
            for index, (account, (_, role)) in enumerate(players.items(), 1):
                guild.enroll_leader(db, f"Void Guild {index}", role, account, 200000)
                ids.append(guild.membership(db, role)["id"])
            for pair in (ids[:2], ids[2:]):
                guild.propose(db, pair, pair[0], "pact", "active")
        for client, _ in (first, ally, rival):
            assert request_result(client, MISSION_ACCEPT, VOID, MISSION_ACCEPT_RESULT)[2] == 1
            assert fields(send(client, native.VOID_LOBBY), ENTER_SCENE)[0][1] == lobby.class_id
            send(client, ENTER_SCENE_OK, 1)
        assert fields(send(first[0], native.VOID_SIGNUP), native.VOID_SIGNED) == [{1: 0}]
        assert fields(send(first[0], native.VOID_CANCEL), native.VOID_CANCELED) == [{1: 0}]
        assert fields(send(first[0], native.VOID_SIGNUP), native.VOID_SIGNED) == [{1: 0}]
        assert not fields(send(ally[0], native.VOID_SIGNUP), native.VOID_TICKET)
        assert not fields(send(first[0], native.VOID_ENTER), ENTER_SCENE)
        paired = send(rival[0], native.VOID_SIGNUP)
        assert fields(paired, native.VOID_READY) == [{1: native.READY_SECONDS}]
        (ticket,) = fields(paired, native.VOID_TICKET)
        (same,) = fields(packets_through_heartbeat(first[0]), native.VOID_TICKET)
        assert (ticket[1], ticket[2], ticket[3]) == (arena.class_id, same[2], 2)
        assert same[3] == 1
        for client, _ in (first, rival):
            assert fields(send(client, native.VOID_ENTER), ENTER_SCENE)[0][1] == arena.class_id
            send(client, ENTER_SCENE_OK, 1)
        assert not fields(send(ally[0], native.VOID_ENTER), ENTER_SCENE)
        with web.transaction() as db:
            roster = activity_matches.members(db, same[2])
            assert {key: member["side"] for key, member in roster.items()} == {first[1]: 1, rival[1]: 2}
        clock.value += 3
        score_round(web, (first, rival), same[2], clock)
        with web.transaction() as db:
            assert activity_matches.match(db, same[2])["result"] == 1
            assert missions.mission_stage(db, ally[1], VOID) == missions.ACCEPTED


def test_werewolf_native_meeting_resolves_the_living_vote(tmp_path):
    """Enter a roster of four, preserve secret roles, and resolve real ballots."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mushroom-village.sqlite3"
    source, arena, quests = arena_profiles()
    village = replace(arena, class_id=570, npcs=())
    quest = quests[0]
    quest["mission_id"] = WOLF
    quest["action"]["activity_match"] = {
        "kind": "werewolf",
        "scene_class": village.class_id,
        "players": 4,
        "duration_seconds": 30,
    }
    clock = 200000
    with (
        patch("pwm.game.global_activity_matches.SystemRandom.choice", side_effect=lambda rows: rows[-1]),
        case.serve(
            source,
            extra_scenes=(village,),
            quest=quests,
            accounts=ACCOUNTS,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        ExitStack() as stack,
    ):
        web.clock = lambda: clock
        players = list(enter_players(case, stack, web, game).values())
        transitions = {}
        for client, role in players:
            assert request_result(client, MISSION_ACCEPT, WOLF, MISSION_ACCEPT_RESULT)[2] == 1
            assert fields(send(client, native.WOLF_OPEN, 1, 4, 20), native.WOLF_OPENED)
            replies = send(client, native.WOLF_SIGNUP)
            if fields(replies, ENTER_SCENE):
                transitions[role] = replies
        for client, role in players:
            (entry,) = fields(transitions.get(role) or packets_through_heartbeat(client), ENTER_SCENE)
            assert entry[1] == village.class_id
            (private,) = [data for opcode, data in send(client, ENTER_SCENE_OK, 1) if opcode == play.WOLF_TYPE]
            snapshot = command_type(play.WOLF_TYPE).FromString(private)
            assert list(snapshot.f1) == [role]
            assert list(snapshot.f2) == [int(role == players[-1][1])]
        first, second, third, wolf = players
        clock += 3
        assert fields(send(first[0], play.START_MEETING), play.MEETING_START)
        for client, _ in (second, third, wolf):
            assert fields(packets_through_heartbeat(client), play.MEETING_START)
        for client, _ in (first, second, third):
            assert not fields(send(client, play.VOTE, wolf[1]), play.WOLF_RESULT)
        tally = send(wolf[0], play.ABSTAIN)
        assert fields(tally, play.MEETING_STOP) == [{}]
        assert fields(tally, play.WOLF_RESULT) == [{1: 0}]
        for client, _ in (first, second, third):
            replies = packets_through_heartbeat(client)
            assert fields(replies, play.MEETING_STOP) == [{}]
            assert fields(replies, play.WOLF_RESULT) == [{1: 0}]
        with web.transaction() as db:
            assert all(missions.mission_stage(db, role, WOLF) == missions.COMPLETED for _, role in players)
        assert fields(send(first[0], native.WOLF_CANCEL), ENTER_SCENE)[0][1] == PUBLIC
