"""Run two Phoenix Vale parties using the composed v0.1 profile and disposable accounts."""

from contextlib import ExitStack
from struct import unpack
from unittest.mock import patch

import pytest
import test_tcp_instance_signal as party
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from acceptance_starts import finish_connection
from loopback_client import position
from prepare_group_visit_acceptance import FLOOR, REWARD, TARGET
from protocol.fixture_fields import integer
from sqlalchemy import insert, select, update
from test_read_message_quest import packets_through_heartbeat

from pwm.db import roles, visits
from pwm.db.copy_rewards import CopyReward
from pwm.db.query import execute
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import COPY_SCENE_RESULT, ENTER_SCENE, LEAVE_COPY_SCENE, MOVE
from pwm.game.global_inventory import load_bag
from pwm.game.global_phoenix import ANSWER, DESTINATION, OPEN, OPEN_PAYLOAD, SOURCE, VIEW

CASE = party.TcpInstanceSignalTest()
ACCOUNTS = dict(enumerate(party.PARTY_ACCOUNTS, 1))


def assignment(client, scene, instance, point):
    """Check the native scene assignment and acknowledge it.

    Args:
        client: Connected TCP client waiting for the map.
        scene: Expected map class.
        instance: Expected room number.
        point: Expected assigned coordinates before wire rounding.
    """
    fields = CASE.wait_fields(client, ENTER_SCENE)
    assert (fields[1], fields[2]) == (scene, instance)
    assert tuple(unpack("<f", fields[field])[0] for field in (6, 7, 8)) == pytest.approx(point, abs=0.005)
    client.send(10276, integer(1, 1))
    packets_through_heartbeat(client)


def login(stack, web, game, role, scene, instance, point):
    """Select an existing role through a regular HTTP ticket and TCP login.

    Args:
        stack: Lifetime of the newly opened connection.
        web: Test world's ticket issuer.
        game: Game listener receiving role selection.
        role: Character ID in the disposable world.
        scene: Expected map class.
        instance: Expected room number.
        point: Expected assigned coordinates.

    Returns:
        Connected client with its scene acknowledged.
    """
    key = party.PARTY_ACCOUNTS[ACCOUNTS[role]]
    client = stack.enter_context(CASE.connect(game, CASE.ticket(web, key)[1]))
    CASE.take(client, 10003)
    client.send(11271, integer(1, role))
    assert CASE.wait_fields(client, 12354) == {1: 0, 2: role}
    assignment(client, scene, instance, point)
    return client


def admit(web, clients, roster, room, instance):
    """Form the party through invitations and admit it through unanimous readiness.

    Args:
        web: World's shared database access.
        clients: Connected participants indexed by character ID.
        roster: Ordered character IDs starting with the leader.
        room: Registered destination template.
        instance: Expected new instance number.
    """
    leader, second, third = roster
    for role in (second, third):
        clients[leader].send(11649, integer(1, role))
        invite = CASE.wait_fields(clients[role], 11422)
        clients[role].send(12720, integer(1, 1) + integer(3, leader) + integer(5, invite[3]))
        for member in roster[: roster.index(role) + 1]:
            CASE.wait_fields(clients[member], 11665)
    clients[leader].send(OPEN, OPEN_PAYLOAD)
    assert CASE.wait_fields(clients[leader], VIEW)[3] == room.class_id
    clients[second].send(ANSWER, OPEN_PAYLOAD)
    assert CASE.wait_fields(clients[second], VIEW)[3] == room.class_id
    clients[third].send(ANSWER, OPEN_PAYLOAD)
    for role in roster:
        assignment(clients[role], room.class_id, instance, room.spawn)
    with web.transaction() as database:
        assert {visits.current(database, role)["instance"] for role in roster} == {instance}


def hit(game, clock, clients, role, instance):
    """Attack this room's live training objective over TCP.

    Args:
        game: Game serving the participants and their shared target.
        clock: Controlled time used to advance the basic attack cooldown.
        clients: Connected participants indexed by character ID.
        role: Character performing the attack.
        instance: Number of the character's room.

    Returns:
        Live room and target HP before the attack was sent.
    """
    state = game.role(ACCOUNTS[role], role)
    attack = game.basic_attack_for(state)
    scene = game.visit_room(instance, game.scenes[DESTINATION].copy_deadline)
    ((actor, target, life),) = game.shared_target_snapshot(scene)
    assert actor.server_id == TARGET and life.hp > 0
    clock.value += attack.effect.cooldown_ms / 1000 + 0.1
    clients[role].send(USE_SKILL, integer(1, attack.skill_id) + integer(2, target))
    return scene, life.hp


def location(game, role):
    """Read the authoritative position from the disposable world database.

    Args:
        game: Game serving the character.
        role: Character ID in the disposable world.

    Returns:
        Map class, instance and stored coordinates.
    """
    state = game.role(ACCOUNTS[role], role)
    return state["scene_class"], state["scene_instance"], tuple(state[axis] for axis in "xyz")


def test_two_profiled_phoenix_parties_restart_and_return(tmp_path):
    """Clear one run, resume the other after restart, then recover its offline participants.

    Args:
        tmp_path: Disposable directory for SQLite across three listener launches.
    """
    profile = load_profile()
    scenes = {scene.class_id: scene for scene in (profile[2], *profile[3]["extra_scenes"])}
    source, room, floor = (scenes[key] for key in (SOURCE, DESTINATION, FLOOR))
    assert source.party_floors == (FLOOR,) and room.copy_reward["item_id"] == REWARD
    assert room.copy_progress and floor.exit_to == SOURCE and source.recovery_point is not None
    deadline = room.copy_deadline
    first, second = room.instance, room.instance + 1
    clock = Clock(deadline - 150)
    origins = {role: (round(source.spawn[0] + role * 0.25, 2), source.spawn[1], source.spawn[2]) for role in ACCOUNTS}
    initial = {role: (SOURCE, source.instance, point) for role, point in origins.items()}
    floor_point = (round(floor.spawn[0] + 0.25, 2), floor.spawn[1], floor.spawn[2])
    database = tmp_path / "phoenix-visits.sqlite3"

    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, party.PARTY_ACCOUNTS, clock=clock) as (web, game),
        ExitStack() as stack,
    ):
        for role, account in ACCOUNTS.items():
            created = game.create_role(account, f"PhoenixCheck{role}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
            assert created["id"] == role
        with web.transaction(write=True) as db:
            for role, account in ACCOUNTS.items():
                assert source.accepts_entry_position(origins[role], source.ground_profile)
                roles.save_stats(db, role, level=15)
                assert roles.update_role_position(db, account, role, origins[role], source, source.ground_profile)
        clients = {role: login(stack, web, game, role, *initial[role]) for role in ACCOUNTS}
        admit(web, clients, (1, 2, 3), room, first)
        admit(web, clients, (4, 5, 6), room, second)
        for role, (handler, _) in game.team_peers().items():
            handler.sync_scene_players()
            assert set(handler.visible_scene_players) == (set((1, 2, 3) if role < 4 else (4, 5, 6)) - {role})

        assert game.transfer_role(ACCOUNTS[5], 5, FLOOR)
        assignment(clients[5], FLOOR, second, floor.spawn)
        clock.value += 1
        clients[5].send(MOVE, position(floor_point))
        assert 10049 not in dict(packets_through_heartbeat(clients[5]))
        inside = location(game, 5)
        assert inside[:2] == (FLOOR, second) and inside[2] == pytest.approx(floor_point, abs=0.005)
        with web.transaction() as db:
            for role, point in origins.items():
                visit = visits.current(db, role)
                assert (visit["origin"], visit["origin_instance"], tuple(visit[axis] for axis in "xyz")) == initial[
                    role
                ]

        other, before = hit(game, clock, clients, 4, second)
        packets_through_heartbeat(clients[4])
        ((_, _, partial),) = game.shared_target_snapshot(other)
        assert 0 < partial.hp < before == 40
        finish_connection(clients[3])
        winning, _ = hit(game, clock, clients, 1, first)
        packets_through_heartbeat(clients[1])
        result = game.group_copy_result(ACCOUNTS[1], 1)
        if result["status"] == "active":
            hit(game, clock, clients, 1, first)
        assert CASE.wait_fields(clients[2], COPY_SCENE_RESULT)[1] == 1
        assert game.group_copy_result(ACCOUNTS[1], 1)["status"] == "cleared"
        for role in (4, 5, 6):
            assert COPY_SCENE_RESULT not in dict(packets_through_heartbeat(clients[role]))
            assert game.group_copy_result(ACCOUNTS[role], role)["status"] == "active"
        assert game.shared_target_snapshot(other)[0][2].hp == partial.hp
        with web.transaction() as db:
            old_visits = {role: dict(visits.current(db, role)) for role in (1, 2)}
        for role in (1, 2):
            clients[role].send(LEAVE_COPY_SCENE)
            assignment(clients[role], *initial[role])
            assert location(game, role) == initial[role]
        assert winning.instance == first
        with web.transaction() as db:
            receipts = list(db.execute(select(CopyReward.character_id, CopyReward.scene_instance, CopyReward.item_id)))
            assert sorted(receipts) == [(1, first, REWARD), (2, first, REWARD)]
            for role in ACCOUNTS:
                assert sum(item.quantity for item in load_bag(db, role).values() if item.item_id == REWARD) == int(
                    role < 3
                )
        with web.transaction(write=True) as db:
            for role, reused in ((1, second), (2, 0)):
                execute(db, insert(visits.Visit).values(old_visits[role] | {"instance": reused}))
                stale = game.visit_room(reused, deadline)
                assert roles.update_role_position(db, ACCOUNTS[role], role, stale.spawn, stale, stale.ground_profile)
        for role, client in clients.items():
            if role != 3:
                finish_connection(client)

    with serve_profile(profile, database, party.PARTY_ACCOUNTS, clock=clock) as (web, game), ExitStack() as stack:
        for role in (1, 2, 3):
            returned = login(stack, web, game, role, *initial[role])
            assert location(game, role) == initial[role]
            finish_connection(returned)
        active = {
            4: login(stack, web, game, 4, DESTINATION, second, room.spawn),
            5: login(stack, web, game, 5, *inside),
        }
        assert location(game, 5) == inside
        assert game.shared_target_snapshot(game.visit_room(second, deadline))[0][2].hp == partial.hp
        assert game.group_copy_result(ACCOUNTS[5], 5)["status"] == "active"
        with web.transaction(write=True) as db:
            assert all(visits.current(db, role) is None for role in (1, 2, 3))
            execute(db, update(visits.Visit).where(visits.Visit.character_id == 6).values(y=2000))
        clock.value = deadline
        game.service_actions()
        for role, client in active.items():
            result = CASE.wait_fields(client, COPY_SCENE_RESULT)
            assert (result[1], result[2]) == (0, DESTINATION)
            client.send(LEAVE_COPY_SCENE)
            assignment(client, *initial[role])
            assert location(game, role) == initial[role]
            finish_connection(client)

    with serve_profile(profile, database, party.PARTY_ACCOUNTS, clock=clock) as (web, game), ExitStack() as stack:
        expected = SOURCE, source.instance, source.recovery_point
        client = login(stack, web, game, 6, *expected)
        assert location(game, 6) == expected
        finish_connection(client)
        with web.transaction() as db:
            assert not list(db.scalars(select(visits.Visit.character_id)))
            assert not list(db.scalars(select(visits.RoomOwner.instance)))
            assert db.scalars(select(visits.InstanceCounter.last_id)).one() == second
