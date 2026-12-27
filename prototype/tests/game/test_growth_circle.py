"""Exercise the unanimous native request flow before crediting a sworn circle."""

from contextlib import ExitStack
from functools import partial

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions, sworn_circles
from pwm.db.roles import owned_role, save_role_progression
from pwm.game import global_brotherhood as native
from pwm.game import local_party
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

QUEST = 5101
ACCOUNTS = fixture.ACCOUNTS | {
    "third": "third-account-test-key-native-sworn-formation",
    "stranger": "stranger-account-test-key-native-sworn-formation",
}
CONTACT = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}


def replies(client, opcode, **fields):
    """Send and observe only native opcodes on this isolated TCP connection."""
    client.send(opcode, command_type(opcode)(**fields).SerializeToString())
    return packets_through_heartbeat(client)


def selected(stack, case, game, web, account, role):
    """Select the supplied role and acknowledge its saved public scene."""
    client = stack.enter_context(case.connect(game, case.ticket(web, ACCOUNTS[account])[1]))
    case.take(client, LOGIN_RESULT)
    client.send(11271, integer(1, role))
    case.take(client, 12354)
    case.read_scene(client, role, level=80, class_id=CITY)
    send(client, ENTER_SCENE_OK, 1)
    packets_through_heartbeat(client)
    return client


def test_three_actual_confirmations_create_a_durable_sworn_circle(tmp_path):
    """Reject outsiders and preserve the real formation and payout across reconnect."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "brotherhood.sqlite3"
    quest = dict(
        mission_id=QUEST,
        prerequisite_id=None,
        scene_class=CITY,
        npc=CONTACT,
        access={"min_level": 80},
        action={"character_objective": {"kind": "form_brotherhood", "target": 3}},
    )
    with case.serve(
        flat_scene(),
        quest=[quest],
        accounts=ACCOUNTS,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    ) as (web, game):
        roles = {
            account: game.create_role(account, f"Circle{account}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for account in ACCOUNTS
        }
        chief = roles["local"]
        with game.world.transaction(write=True) as db:
            party = local_party.create(db, chief)
            local_party.join(db, roles["second"], party)
            for account, role in roles.items():
                save_role_progression(db, dict(owned_role(db, account, role), level=80))
        with ExitStack() as stack:
            clients = {account: selected(stack, case, game, web, account, role) for account, role in roles.items()}
            leader = clients["local"]
            for client in clients.values():
                assert request_result(client, MISSION_ACCEPT, QUEST, MISSION_ACCEPT_RESULT)[2] == 1
            refused = replies(leader, native.CREATE, f1="Circle for Trial", f2=False)
            assert [
                command_type(native.CREATE_FAILED).FromString(raw).f1
                for kind, raw in refused
                if kind == native.CREATE_FAILED
            ] == [1]
            invalid = replies(leader, native.TRY_CREATE)
            assert (
                next(
                    command_type(native.TRY_RESULT).FromString(raw).f1
                    for kind, raw in invalid
                    if kind == native.TRY_RESULT
                )
                != 0
            )
            with game.world.transaction(write=True) as db:
                local_party.join(db, roles["third"], party)
            valid = replies(leader, native.TRY_CREATE)
            assert (
                next(
                    command_type(native.TRY_RESULT).FromString(raw).f1
                    for kind, raw in valid
                    if kind == native.TRY_RESULT
                )
                == 0
            )
            assert any(
                kind == native.INVITE for kind, _ in replies(leader, native.CREATE, f1="Circle for Trial", f2=False)
            )
            for account in ("stranger", "second", "second"):
                replies(clients[account], native.CONFIRM, f1=True, f2=chief, f3="Circlelocal")
            with game.world.transaction() as db:
                assert sworn_circles.membership(db, chief) is None
            replies(clients["third"], native.CONFIRM, f1=True, f2=chief, f3="Circlelocal")
            with game.world.transaction() as db:
                circle = sworn_circles.membership(db, chief)
                assert {member["id"] for member in sworn_circles.members(db, circle["id"])} == {
                    roles["local"],
                    roles["second"],
                    roles["third"],
                }
                assert missions.mission_stage(db, chief, QUEST) == missions.COMPLETED
                assert missions.mission_stage(db, roles["stranger"], QUEST) == missions.ACCEPTED
            assert request_result(leader, MISSION_COMMIT, QUEST, MISSION_COMMIT_RESULT)[2] == 1
            assert request_result(leader, MISSION_COMMIT, QUEST, MISSION_COMMIT_RESULT)[2] == 0
        with ExitStack() as stack:
            leader = selected(stack, case, game, web, "local", chief)
            snapshot = [
                command_type(native.CIRCLE_SYNC).FromString(raw)
                for kind, raw in replies(leader, native.OWN_CIRCLE)
                if kind == native.CIRCLE_SYNC
            ]
            assert [(msg.f1, msg.f2, msg.f3, list(msg.f7)) for msg in snapshot] == [
                (circle["id"], "Circle for Trial", chief, [chief, roles["second"], roles["third"]])
            ]
