"""Exercise both a confirmed private fight and a fee selected by a menu."""

from dataclasses import replace
from functools import partial

import pytest
import test_global_game as fixture
from loopback_client import integer, position
from test_mission_choices import CHOICE, LEFT, PRIOR, RIGHT, profiles
from test_mission_pickups import CITY, RECIPIENT, SPAWN, flat_scene
from test_personal_copy_trials import COPY, ENTER_SCENE, SKILL, fields, trial_profiles
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import TARGET_HP, USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK, MOVE, GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT


def send(client, command, *args):
    """Send scalar fields and wait for the ensuing server responses.

    Args:
        client: Connected TCP client.
        command: Native request identifier.
        args: Scalar protocol fields in tag order.

    Returns:
        Messages received before the next heartbeat reply.
    """
    client.send(command, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
    return packets_through_heartbeat(client)


def move_client(client, point):
    """Finish movement before issuing a location-dependent request.

    Args:
        client: Connected TCP client.
        point: Destination on the fixture's flat ground.
    """
    client.send(MOVE, position(point))
    packets_through_heartbeat(client)


def mixed_objectives():
    """Mount a private fight and an independently payable fee in one choice.

    Returns:
        A list of profile rows, the private scene and its combat configuration.
    """
    quests = profiles()
    parent, _, trial, fee = quests
    parent["silver"] = 10
    giver = parent["npc"]
    _, room, known, combat = trial_profiles()
    actor = known[0]["action"]["copy_scene"]["defeat_targets"][0]
    existing = known[1]["mission_id"]
    room = replace(room, npcs=tuple(npc for npc in room.npcs if npc.server_id != actor + 1))
    combat["targets"] = [
        dict(target, requires_mission=LEFT) if target["server_id"] == actor else target
        for target in combat["targets"]
        if target["server_id"] == actor or target["requires_mission"] == existing
    ]
    quests.append(dict(known[1], npc=giver))
    trial.update(
        npc=giver,
        turn_in_npc=giver,
        action={
            "copy_scene": known[0]["action"]["copy_scene"] | {"defeat_targets": [actor], "return_position": list(SPAWN)}
        },
    )
    fee.update(
        npc=giver,
        turn_in_npc=giver,
        prerequisite_id=PRIOR,
        choice_alternative=True,
        action={"pay_silver": 7},
        silver=0,
    )
    return quests, room, combat


@pytest.mark.parametrize("option", ["trial", "fee", "legacy_fee", "busy_trial"])
def test_choice_preserves_battle_and_payment_checks(tmp_path, option):
    """Require the actual room victory or fee at its own NPC only once.

    Args:
        tmp_path: Isolated world database directory.
        option: Selected battle, selected fee, ordinary fee or a room already in use.
    """
    quests, room, combat = mixed_objectives()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mix.sqlite3"
    selected = LEFT if option == "trial" else RIGHT
    opposite = RIGHT if option == "trial" else LEFT
    configured = dict(
        quest=quests,
        extra_scenes=(room,),
        combat=combat,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    with (
        case.serve(flat_scene(), **configured) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "Objective")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
        assert not fields(send(client, MISSION_SPECIAL_OPERATE, LEFT), ENTER_SCENE)
        if option == "busy_trial":
            assert request_result(client, MISSION_ACCEPT, quests[-1]["mission_id"], MISSION_ACCEPT_RESULT)[2] == 1
        if option == "legacy_fee":
            assert request_result(client, MISSION_ACCEPT, RIGHT, MISSION_ACCEPT_RESULT)[2] == 1
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT) == {2: 0}
        else:
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT)[2] == 1
            if option == "busy_trial":
                denied = send(client, MISSION_STATE_REQUEST, CHOICE, 0, missions.COMPLETED)
                assert not fields(denied, MISSION_COMMIT_RESULT)
                with game.world.transaction() as database:
                    assert missions.mission_stage(database, role, CHOICE) == missions.ACCEPTED
                    assert missions.mission_stage(database, role, LEFT) is None
                    assert missions.selected_successor(database, role, CHOICE) is None
                    assert wallet_balance(database, role, SILVER_COIN, 0) == 10
            responses = send(client, MISSION_STATE_REQUEST, CHOICE, int(selected == RIGHT), missions.COMPLETED)
            assert fields(responses, MISSION_COMMIT_RESULT) == [{1: CHOICE, 2: 1}]
        assert request_result(client, MISSION_COMMIT, selected, MISSION_COMMIT_RESULT) == {1: selected, 2: 0}
        assert not fields(send(client, MISSION_SPECIAL_OPERATE, LEFT), ENTER_SCENE)
        move_client(client, SPAWN)
        assert request_result(client, MISSION_ACCEPT, opposite, MISSION_ACCEPT_RESULT) == {2: 0}
        if selected == LEFT:
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0
            assert fields(send(client, MISSION_SPECIAL_OPERATE, LEFT), ENTER_SCENE)[0][1] == COPY
            send(client, ENTER_SCENE_OK, 1)
            actor = room.npcs[0].server_id
            hit = send(client, USE_SKILL, SKILL, actor)
            assert fields(hit, TARGET_HP) == [{1: actor, 2: 0}]
            assert fields(hit, ENTER_SCENE)[0][1] == CITY
            send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_COMMIT, selected, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, selected, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as database:
            assert missions.mission_stage(database, role, selected) == missions.TURNED_IN
            assert missions.mission_stage(database, role, opposite) is None
            expected_wallet = {"trial": 23, "fee": 14, "legacy_fee": 3, "busy_trial": 14}
            assert wallet_balance(database, role, SILVER_COIN, 0) == expected_wallet[option]
            assert missions.selected_successor(database, role, CHOICE) == (None if option == "legacy_fee" else selected)


def test_selected_area_is_pending_until_every_timed_receipt(tmp_path):
    """Preserve the selected side while checking its areas before accepting a report.

    Args:
        tmp_path: Isolated world database directory.
    """
    quests = profiles()
    contact = quests[1]["npc"]
    points = ((0.75, 2.5, 0.25), (1.75, 2.5, 0.25), (2.75, 2.5, 0.25))
    quests[2].update(
        npc=contact,
        area_prerequisite={
            "area_mission_id": LEFT,
            "scene_class": CITY,
            "areas": [{"position": list(point), "radius": 0.2, "seconds": 3} for point in points],
        },
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "areas.db"
    with case.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        now = 100
        web.clock = lambda: now
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "AreaChoice")
            case.read_scene(client, role, class_id=CITY)
            send(client, ENTER_SCENE_OK, 1)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            move_client(client, points[0])
            send(client, MISSION_STATE_REQUEST, LEFT, 0, missions.ACCEPTED)
            now += 3
            send(client, MISSION_STATE_REQUEST, LEFT, 0, missions.COMPLETED)
            with web.transaction() as database:
                assert not missions.area_receipts(database, role, LEFT)
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT)[2] == 1
            selected = send(client, MISSION_STATE_REQUEST, CHOICE, 0, missions.COMPLETED)
            assert fields(selected, MISSION_COMMIT_RESULT) == [{1: CHOICE, 2: 1}]
            assert not fields(selected, MISSION_ACCEPT_RESULT)
            assert request_result(client, MISSION_ACCEPT, LEFT, MISSION_ACCEPT_RESULT) == {2: 0}
            assert request_result(client, MISSION_ACCEPT, RIGHT, MISSION_ACCEPT_RESULT) == {2: 0}
            with web.transaction() as database:
                assert missions.selected_successor(database, role, CHOICE) == LEFT
                assert wallet_balance(database, role, SILVER_COIN, 0) == 11
            for index, point in enumerate(points):
                move_client(client, point)
                send(client, MISSION_STATE_REQUEST, LEFT, index, missions.ACCEPTED)
                now += 2
                send(client, MISSION_STATE_REQUEST, LEFT, index, missions.COMPLETED)
                with web.transaction() as database:
                    assert len(missions.area_receipts(database, role, LEFT)) == index
                now += 1
                send(client, MISSION_STATE_REQUEST, LEFT, index, missions.COMPLETED)
                with web.transaction() as database:
                    assert len(missions.area_receipts(database, role, LEFT)) == index + 1
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, LEFT, MISSION_ACCEPT_RESULT)[2] == 1
            client.send(10254, integer(1, LEFT) + integer(3, 3) + integer(4, 6003))
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0


@pytest.mark.parametrize("interaction", [False, True])
def test_selected_walk_uses_the_missions_own_goal_and_report_contact(tmp_path, interaction):
    """Keep the route and require its movement and optional interaction before settling."""
    quests = profiles()
    contact = quests[0]["npc"]
    goal = (1.75, 2.5, 0.25)
    action = {"position": list(goal), "radius": 0.2}
    if interaction:
        action["requires_interaction"] = True
    quests[2].update(
        choice_alternative=True,
        prerequisite_id=PRIOR,
        npc=contact,
        turn_in_npc=contact,
        action=action,
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "walking-choice.sqlite3"
    with case.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "WalkChoice")
            case.read_scene(client, role, class_id=CITY)
            send(client, ENTER_SCENE_OK, 1)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT)[2] == 1
            assert fields(send(client, MISSION_STATE_REQUEST, CHOICE, 0, missions.COMPLETED), MISSION_COMMIT_RESULT)
            move_client(client, SPAWN)
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0
            if interaction:
                send(client, MISSION_STATE_REQUEST, LEFT, 0, missions.COMPLETED)
            move_client(client, goal)
            if interaction:
                with web.transaction() as connection:
                    assert missions.mission_stage(connection, role, LEFT) == missions.ACCEPTED
                send(client, MISSION_STATE_REQUEST, LEFT, 0, missions.COMPLETED)
            with web.transaction() as connection:
                assert missions.mission_stage(connection, role, LEFT) == missions.COMPLETED
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0
            move_client(client, SPAWN)
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0
            with web.transaction() as connection:
                assert missions.selected_successor(connection, role, CHOICE) == LEFT
                assert wallet_balance(connection, role, SILVER_COIN, 0) == 13


def test_selected_countdown_starts_once_and_preserves_receipt(tmp_path):
    """Settle a timer anchored to the selected branch and its own reporting contact."""
    quests = profiles()
    quests[-1].update(npc=quests[1]["npc"], action={"countdown_seconds": 20})
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "countdown-choice.sqlite3"
    with case.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        now = 100
        web.clock = lambda: now
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "TimerChoice")
            case.read_scene(client, role, class_id=CITY)
            send(client, ENTER_SCENE_OK, 1)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            move_client(client, RECIPIENT)
            assert request_result(client, MISSION_ACCEPT, RIGHT, MISSION_ACCEPT_RESULT) == {2: 0}
            assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT)[2] == 1
            responses = send(client, MISSION_STATE_REQUEST, CHOICE, 1, missions.COMPLETED)
            assert fields(responses, MISSION_COMMIT_RESULT) == [{1: CHOICE, 2: 1}]
            now += 19
            assert not fields(send(client, MISSION_STATE_REQUEST, CHOICE, 0, missions.COMPLETED), MISSION_COMMIT_RESULT)
            assert request_result(client, MISSION_COMMIT, RIGHT, MISSION_COMMIT_RESULT)[2] == 0
            with web.transaction(write=True) as db:
                due, active = missions.mission_timers(db, role, now, mission_ids=(LEFT, RIGHT))
                assert not due and active == [(RIGHT, 120)]
                assert missions.mission_stage(db, role, LEFT) is None
            now += 1
            assert request_result(client, MISSION_COMMIT, RIGHT, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, RIGHT, MISSION_COMMIT_RESULT)[2] == 0
            with web.transaction() as db:
                assert missions.mission_stage(db, role, RIGHT) == missions.TURNED_IN
                assert missions.selected_choice_outcome(db, role, CHOICE) == (1, ())
