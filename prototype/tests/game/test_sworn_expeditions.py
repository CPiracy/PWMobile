"""Verify repeated sworn expeditions through live group TCP admission and combat."""

from contextlib import ExitStack
from dataclasses import replace
from functools import partial
from time import sleep
from unittest.mock import patch

import test_global_game as fixture
from loopback_client import integer, pending_packets, position
from test_growth_circle import ACCOUNTS
from test_growth_circle import QUEST as FORMATION
from test_guild_commissions import fields, send
from test_personal_copy_trials import ENTER_SCENE, PUBLIC, SKILL, START, TARGET_POSITIONS, TARGETS, trial_profiles
from test_read_message_quest import request_result

from pwm.db import missions, party, sworn_circles, sworn_expeditions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game import local_party
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL, load_shared_spawns
from pwm.game.global_game import ENTER_SCENE_OK, LEAVE_COPY_SCENE, MOVE, GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_SPECIAL_OPERATE,
)
from pwm.protocol.global_wire import LOGIN_RESULT

ROUND, ROOM, ACTOR = 5107, 57, 11194
TARGET = TARGETS[0][0]
CONTACT = {"data_id": ACTOR, "position": list(START), "radius": 0.3}
PLAYERS = {key: value for key, value in ACCOUNTS.items() if key != "stranger"}


def profiles():
    """Mount a separate shared room and a verified public arrival point."""
    source, template, _, combat = trial_profiles()
    source = replace(source, npcs=(SceneNpc(81194, ACTOR, START, 1, 1),))
    npc = next(npc for npc in template.npcs if npc.server_id == TARGET)
    room = replace(template, class_id=ROOM, personal_copy=False, npcs=(npc,))
    formation = dict(
        mission_id=FORMATION,
        prerequisite_id=None,
        scene_class=PUBLIC,
        npc=CONTACT,
        access={"min_level": 80},
        action={"character_objective": {"kind": "form_brotherhood", "target": 3}},
    )
    quest = dict(
        mission_id=ROUND,
        prerequisite_id=FORMATION,
        scene_class=PUBLIC,
        npc=CONTACT,
        silver=41,
        action={
            "sworn_expedition": {
                "scene_class": ROOM,
                "entry_scene": PUBLIC,
                "entry": CONTACT,
                "rounds": 2,
                "members": 3,
                "targets": [TARGET],
            }
        },
    )
    combat["targets"] = [{"scene_class": ROOM, "server_id": TARGET, "hp": 15, "shared_respawn_ms": 720000}]
    return source, room, (formation, quest), combat


def enter_room(case, client, opcode, destination, mission=None):
    """Wait for the scene assignment even when it follows the first heartbeat."""
    arguments = () if mission is None else ((1, mission),)
    assignments = fields(send(case, client, opcode, arguments), ENTER_SCENE)
    for _ in range(8):
        if assignments:
            break
        assignments = fields(send(case, client, 1), ENTER_SCENE)
    (entry,) = assignments
    assert entry[1] == destination
    send(case, client, ENTER_SCENE_OK, ((1, 1),))
    return entry


def enter_roles(stack, case, game, web, roles):
    """Select each role and acknowledge its last committed position."""
    clients = []
    for account, role in roles.items():
        client = stack.enter_context(case.connect(game, case.ticket(web, PLAYERS[account])[1]))
        case.take(client, LOGIN_RESULT)
        (entry,) = fields(send(case, client, 11271, ((1, role),)), ENTER_SCENE)
        assert entry[5] == role
        send(case, client, ENTER_SCENE_OK, ((1, 1),))
        clients.append(client)
    return clients


def test_each_round_requires_three_actual_fighters_and_survives_reconnect(tmp_path):
    """Reject idle helpers, count two independent victories and pay each role once."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "sworn-expeditions.sqlite3"
    source, room, quests, combat = profiles()
    tick = 2_000_000_000
    with (
        case.serve(
            source,
            extra_scenes=(room,),
            quest=list(quests),
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            accounts=PLAYERS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: tick),
    ):
        web.clock = lambda: 200000 + tick / 1e9
        roles = {
            account: game.create_role(account, f"Sworn{account}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for account in PLAYERS
        }
        leader = roles["local"]
        with web.transaction(write=True) as db:
            group = local_party.create(db, leader)
            sworn_circles.create(db, leader, "Fixture Circles", roles.values(), 200000)
            for account, role in roles.items():
                if role != leader:
                    local_party.join(db, role, group)
                save_role_progression(db, dict(owned_role(db, account, role), level=80))
                assert missions.accept(db, role, FORMATION, missions.TURNED_IN, None)
        with ExitStack() as stack:
            clients = enter_roles(stack, case, game, web, roles)
            for client in clients:
                assert request_result(client, MISSION_ACCEPT, ROUND, MISSION_ACCEPT_RESULT)[2] == 1
            rounds = []
            for fighters, total in (([0, 0, 1], 0), ([0, 1, 2], 1), ([0, 1, 2], 2)):
                for _ in range(100):
                    if all(
                        role in game.team_peers() and game.team_peers()[role][1].room[0] == PUBLIC
                        for role in roles.values()
                    ):
                        break
                    sleep(0.01)
                with game.connections_lock:
                    lead = next(handler for handler in game.connections if handler.role_id == leader)
                with web.transaction() as db:
                    lesson = game.missions[ROUND]
                    assignment = party.party_for(db, leader)
                    circle = sworn_circles.membership(db, leader)
                    board = game.sworn_expeditions
                    peers = game.team_peers()
                    checks = [
                        (
                            account,
                            role,
                            peers.get(role, (None, None))[1].room if role in peers else None,
                            peers[role][0].scene_acknowledged if role in peers else None,
                            game.saved_mission_contact_reached(
                                db, owned_role(db, account, role), lead.scene, board.contacts[ROUND]
                            ),
                            missions.mission_stage(db, role, ROUND),
                        )
                        for account, role in roles.items()
                    ]
                    assert board.roster(db, lead, lesson, assignment, circle), (total, checks)
                entries = [enter_room(case, client, MISSION_SPECIAL_OPERATE, ROOM, ROUND) for client in clients]
                assert len({entry[2] for entry in entries}) == 1
                instance = entries[0][2]
                assert instance not in rounds
                rounds.append(instance)
                for client in clients:
                    tick += 2_000_000_000
                    client.send(MOVE, position(TARGET_POSITIONS[0]))
                    send(case, client, 1)
                hp = 15
                for index in fighters:
                    tick += 2_000_000_000
                    client = clients[index]
                    with game.connections_lock:
                        (handler,) = [h for h in game.connections if h.role_id == entries[index][5]]
                        wire = handler.visible_shared_targets[TARGET][0]
                    client.send(USE_SKILL, integer(1, SKILL) + integer(2, wire))
                    hp -= 5
                    for opcode, _ in pending_packets(client, "expedition damage"):
                        if opcode != SHOW_DAMAGE:
                            continue
                        with web.transaction() as db:
                            state = load_shared_spawns(db, ROOM, instance).get(TARGET)
                            if state is not None and state.hp == hp:
                                break
                    else:
                        raise AssertionError(f"Native attack did not reach the expedition target: {index}, {hp}")
                assert hp == 0
                with web.transaction() as db:
                    assert sworn_expeditions.expedition(db, instance)["result"] == ("cleared" if total else "failed")
                    for role in roles.values():
                        assert bool(sworn_expeditions.member(db, instance, role)["qualified"]) == bool(total)
                        if total < 2:
                            assert missions.active_objective_count(db, role, ROUND) == total
                        else:
                            assert missions.mission_stage(db, role, ROUND) == missions.COMPLETED
                if total < 2:
                    for client in clients:
                        enter_room(case, client, LEAVE_COPY_SCENE, PUBLIC)
        with ExitStack() as stack:
            clients = enter_roles(stack, case, game, web, roles)
            for client in clients:
                enter_room(case, client, LEAVE_COPY_SCENE, PUBLIC)
                assert request_result(client, MISSION_COMMIT, ROUND, MISSION_COMMIT_RESULT)[2] == 1
                assert request_result(client, MISSION_COMMIT, ROUND, MISSION_COMMIT_RESULT)[2] == 0
