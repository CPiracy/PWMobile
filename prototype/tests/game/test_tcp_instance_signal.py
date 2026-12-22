"""Verify the instance voice route from a native party admission."""

import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from functools import partial
from struct import pack, unpack
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
import test_phoenix_deadline
from loopback_client import pending_packets
from protocol.fixture_fields import integer, scalar_fields
from sqlalchemy import select, update
from test_local_world import request

from pwm.db import copy_rewards, roles, visits
from pwm.db.errors import IntegrityError
from pwm.db.ground_items import Drop
from pwm.db.query import execute
from pwm.game import local_party
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_phoenix import (
    ANSWER,
    DESTINATION,
    NO,
    OPEN,
    OPEN_PAYLOAD,
    RETRY_BUFFER_SECONDS,
    SOURCE,
    WINDOW_SECONDS,
)
from pwm.game.navigation import PoleGrid

PARTY_ACCOUNTS = {f"user{i}": f"local-two-team-instance-fixture-{i}" for i in range(6)}
SIGNAL = "/world/party/instance/signal"
PARTY_SIGNAL = "/world/party/signal"
INACTIVE = {"error": "active_party_instance_required"}
MUTED = {"enabled": False, "samples": []}
ENABLED = MUTED | {"enabled": True}
SAMPLE = {"samples": [128, 138, 148, 138, 128, 118, 108, 118] * 8}


class TcpInstanceSignalTest(unittest.TestCase):
    """Use one real TCP roster and the corresponding HTTP sessions."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def wait_fields(self, client, expected):
        """Read an asynchronous assignment or outcome across heartbeats.

        Args:
            client: Local test connection.
            expected: Command carrying the result.

        Returns:
            Decoded scalar fields.
        """
        for opcode, payload in pending_packets(client, expected):
            if opcode == expected:
                return dict(scalar_fields(payload))

    def assign(self, client, scene):
        """Wait for the registered TCP room and confirm scene readiness."""
        fields = self.wait_fields(client, 10954)
        self.assertEqual((fields[1], fields[2]), (scene.class_id, scene.instance))
        client.send(10276, integer(1, 1))
        self.replies(client)

    def test_two_live_parties_complete_independent_instances(self):
        """Keep the explicit admission roster working for parallel parties."""
        self.check_two_live_parties(named=True)

    def test_two_live_parties_without_named_roster(self):
        """Admit two complete live parties without a profiled character list."""
        self.check_two_live_parties(named=False)

    def test_renewed_membership_does_not_restore_live_visit(self):
        """Keep a renewed member out of the old visit until a new admission."""
        self.check_two_live_parties(named=True, renew=True)

    def test_renewed_main_floor_member_does_not_receive_victory(self):
        """Keep the old group result private after a membership change."""
        self.check_main_floor_result(won=True)

    def test_renewed_main_floor_member_does_not_receive_timeout(self):
        """Keep the old group timeout private after a membership change."""
        self.check_main_floor_result(won=False)

    def check_main_floor_result(self, *, won):
        """Check membership when publishing a shared result on the admission map.

        Args:
            won: Whether the remaining team defeats the target or reaches the deadline.
        """
        with self.two_live_parties(named=True) as (web, game, clients, _, origins):
            with web.transaction(write=True) as database:
                membership = local_party.party_for(database, 3)
                local_party.leave(database, 3, membership["id"], membership["membership_id"])
                local_party.join(database, 3, membership["id"])
            self.assertIsNone(game.group_copy_result("user2", 3))
            if won:
                clients[1].send(12890, integer(1, 9212) + integer(2, 9210))
            else:
                web.clock = lambda: game.scenes[DESTINATION].copy_deadline
            for role in (1, 2):
                outcome = self.wait_fields(clients[role], 11977)
                self.assertEqual((outcome[1], outcome[2]), (int(won), DESTINATION))
            departed, _ = game.team_peers()[3]
            departed.sync_scene_players()
            self.assertTrue({10528, 10672, 11038, 11977}.isdisjoint(dict(self.replies(clients[3]))))
            clients[3].send(10449)
            self.assign(clients[3], game.scenes[SOURCE])
            restored = game.role("user2", 3)
            self.assertEqual(tuple(restored[key] for key in "xyz"), origins[3])

    @contextmanager
    def two_live_parties(
        self, *, named, renew=False, deadline=None, clock=None, floor_target=None, prepare_zero_template=False
    ):
        """Hold six live participants on one map while each group finishes separately.

        Args:
            named: Restrict entry to the original six roles.
            renew: Enable random party loot for the renewed membership scenario.
            deadline: Optional absolute room deadline in world seconds.
            clock: Optional time source installed before admitting either group.
            floor_target: Optional shared actor configuration for the secondary floor.
            prepare_zero_template: Keep both parties in the world with a zero-instance room template.

        Yields:
            Web and game servers, connected clients, test identities and origin points.
        """
        accounts = PARTY_ACCOUNTS.copy()
        origins = {role: (role * 1.25, 2.5, 3.75) for role in range(1, 7)}
        source = Scene(
            SOURCE,
            (0, 0, 0),
            phoenix_readiness=True,
            party_instance_size=3,
            party_floors=(91,),
            phoenix_admission_roles=tuple(range(1, 7)) if named else (),
        )
        floor = Scene(
            91, (7, 8, 9), exit_to=SOURCE, exit_position=(10, 11, 12), party_ground_loot=True, random_party_loot=renew
        )
        room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
        if prepare_zero_template:
            room = replace(room, instance=0)
        if floor_target is not None:
            actor = SceneNpc(floor_target["server_id"], 9221, floor.spawn, 1, 2)
            floor = replace(floor, npcs=(actor,))
            combat = combat | {"targets": [*combat["targets"], floor_target]}
        if deadline is not None:
            room = replace(room, copy_deadline=deadline)
        if not named:
            room = replace(
                room, copy_reward={"role_ids": "participants", "item_id": 11002, "quantity": 1, "grant_on_clear": True}
            )
        with (
            self.serve(
                source,
                extra_scenes=(room, floor),
                bag=BagProfile(1, {11002: BagItem(5, False, pickup_bound=True)}),
                combat=combat,
                accounts=accounts,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            ExitStack() as stack,
        ):
            if clock is not None:
                web.clock = clock
            elif deadline is None:
                web.clock = lambda: 1000
            clients, tokens = {}, {}
            for role, key in enumerate(accounts.values(), 1):
                tokens[role], ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                clients[role] = client
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"Member{role}"), role)
                self.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(13032, fixture.position(origins[role]))
                self.replies(client)
            for leader in (1, 4):
                with web.transaction(write=True) as db:
                    party = local_party.create(db, leader)
                    for role in (leader + 1, leader + 2):
                        local_party.join(db, role, party)
                if prepare_zero_template:
                    continue
                for index, command in enumerate((OPEN, ANSWER, ANSWER)):
                    client = clients[leader + index]
                    client.send(command, OPEN_PAYLOAD)
                    if index < 2:
                        replies = dict(self.replies(client))
                        self.assertIn(11354, replies)
                        self.assertNotIn(10954, replies)
                for role in range(leader, leader + 3):
                    self.assign(clients[role], room if leader == 1 else replace(room, instance=38))

            yield web, game, clients, tokens, origins

    def test_cancelled_readiness_and_zero_template_preserve_instance_identity(self):
        """Allocate once per successful admission and reject a stale or zero saved room."""
        now = 1000
        with self.two_live_parties(named=False, clock=lambda: now, prepare_zero_template=True) as (
            web,
            game,
            clients,
            _,
            origins,
        ):
            source, room = game.scenes[SOURCE], game.scenes[DESTINATION]
            floor = game.scenes[91]

            def storage(counter, assigned):
                """Check the allocation counter, membership and every saved location.

                Args:
                    counter: Last allocated positive room number.
                    assigned: Expected mapping from visiting roles to their live rooms.
                """
                with web.transaction() as db:
                    self.assertEqual(db.scalars(select(visits.InstanceCounter.last_id)).one(), counter)
                    self.assertEqual(
                        {
                            role: instance
                            for role, instance in db.execute(select(visits.Visit.character_id, visits.Visit.instance))
                        },
                        assigned,
                    )
                    self.assertEqual(set(db.scalars(select(visits.RoomOwner.instance))), set(assigned.values()))
                for role in clients:
                    saved = game.role(f"user{role - 1}", role)
                    self.assertEqual(
                        (saved["scene_class"], saved["scene_instance"]),
                        (DESTINATION, assigned[role]) if role in assigned else (SOURCE, source.instance),
                    )
                    point = room.spawn if role in assigned else origins[role]
                    self.assertEqual(tuple(saved[axis] for axis in "xyz"), point)
                    if role in assigned:
                        self.assertEqual(game.group_copy_result(f"user{role - 1}", role)["status"], "active")

            def readiness(roster, sender, opcode, states, payload=OPEN_PAYLOAD):
                """Verify each member sees the same readiness result without a transfer.

                Args:
                    roster: Ordered party members.
                    sender: Role sending the current response.
                    opcode: Readiness action.
                    states: Expected state for each member.
                    payload: Encoded request or reply.
                """
                clients[sender].send(opcode, payload)
                for role in (sender, *(role for role in roster if role != sender)):
                    frames = self.replies(clients[role])
                    self.assertNotIn(10954, dict(frames))
                    ready = [list(scalar_fields(body)) for message, body in frames if message == 11354]
                    self.assertEqual(len(ready), 1)
                    self.assertEqual([value for field, value in ready[0] if field == 1], list(roster))
                    self.assertEqual([value for field, value in ready[0] if field == 2], states)

            def open_check(roster):
                """Advance the given party to its last pending response."""
                readiness(roster, roster[0], OPEN, [1, 0, 0])
                readiness(roster, roster[1], ANSWER, [1, 1, 0])

            def finish(roster, instance):
                """Confirm the last response and verify the allocated room.

                Args:
                    roster: Ordered party members.
                    instance: Expected room number for every participant.
                """
                clients[roster[-1]].send(ANSWER, OPEN_PAYLOAD)
                for role in roster:
                    self.assign(clients[role], replace(room, instance=instance))

            first, second = (1, 2, 3), (4, 5, 6)
            storage(0, {})
            open_check(first)
            finish(first, 1)
            storage(1, dict.fromkeys(first, 1))
            open_check(second)
            readiness(second, second[-1], ANSWER, [4, 4, 4], integer(1, DESTINATION) + integer(2, NO))
            storage(1, dict.fromkeys(first, 1))
            clients[second[-1]].send(ANSWER, OPEN_PAYLOAD)
            for role in second:
                self.assertTrue({10954, 11354}.isdisjoint(dict(self.replies(clients[role]))))
            storage(1, dict.fromkeys(first, 1))
            now += WINDOW_SECONDS + RETRY_BUFFER_SECONDS
            open_check(second)
            finish(second, 2)
            storage(2, dict.fromkeys(first, 1) | dict.fromkeys(second, 2))

            for role in first:
                clients[role].send(10449)
                self.assign(clients[role], source)
            storage(2, dict.fromkeys(second, 2))
            now += WINDOW_SECONDS + RETRY_BUFFER_SECONDS
            open_check(first)
            finish(first, 3)
            storage(3, dict.fromkeys(first, 3) | dict.fromkeys(second, 2))
            with web.transaction(write=True) as db:
                for role, stale in ((1, 2), (2, 0)):
                    execute(db, update(visits.Visit).where(visits.Visit.character_id == role).values(instance=stale))
                    execute(db, update(roles.Role).where(roles.Role.character_id == role).values(scene_instance=stale))

        _, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
        with (
            self.serve(
                source,
                extra_scenes=(room, floor),
                bag=BagProfile(1, {11002: BagItem(5, False, pickup_bound=True)}),
                combat=combat,
                accounts=PARTY_ACCOUNTS,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            ExitStack() as stack,
        ):
            web.clock = lambda: now
            clients = {}
            for role, key in enumerate(PARTY_ACCOUNTS.values(), 1):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                clients[role] = client
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                expected = source if role in (1, 2) else replace(room, instance=3 if role == 3 else 2)
                fields = self.wait_fields(client, 10954)
                self.assertEqual((fields[1], fields[2]), (expected.class_id, expected.instance))
                point = origins[role] if role in (1, 2) else room.spawn
                self.assertEqual(tuple(unpack("<f", fields[field])[0] for field in (6, 7, 8)), point)
                client.send(10276, integer(1, 1))
                self.replies(client)
            storage(3, {3: 3, 4: 2, 5: 2, 6: 2})

    def test_two_disconnected_expired_groups_return_to_checked_safe_after_restart(self):
        """Return every expired offline participant to the source Safe after a terrain change."""
        now = 1000
        with self.two_live_parties(named=False, clock=lambda: now) as (web, game, clients, _, origins):
            source, room, floor = (game.scenes[key] for key in (SOURCE, DESTINATION, 91))
            for role, instance in ((2, 37), (5, 38)):
                self.assertTrue(game.transfer_role(f"user{role - 1}", role, floor.class_id))
                self.assign(clients[role], replace(floor, instance=instance))
            for client in clients.values():
                client.socket.shutdown(socket.SHUT_RDWR)
            wait = monotonic() + 3
            while game.team_peers() and monotonic() < wait:
                sleep(0.01)
            self.assertFalse(game.team_peers())
            now = room.copy_deadline
            game.service_actions()
            for role in clients:
                self.assertEqual(game.group_copy_result(f"user{role - 1}", role)["status"], "timeout")
            with web.transaction() as db:
                self.assertEqual(set(db.scalars(select(visits.Visit.character_id))), set(origins))
                self.assertEqual(set(db.scalars(select(visits.RoomOwner.instance))), {37, 38})

        cell = pack("<IBBHH", 0, 1, 0, 600, 550)
        ground = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 8.0, 4.0, 10.0, 16, 8) + cell * 128)
        safe = (0.75, 6.0, 0.25)
        current_source = replace(
            source,
            spawn=(0.25, 6.0, 0.25),
            ground=ground,
            require_ground_contact=True,
            recovery_point=safe,
        )
        self.assertTrue(current_source.accepts_entry_position(safe, current_source.ground_profile))
        for point in origins.values():
            self.assertIsNotNone(ground.cell_at(point[0], point[2]))
            self.assertFalse(current_source.accepts_saved_position(point, current_source.ground_profile))
        _, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
        with self.serve(
            current_source,
            extra_scenes=(room, replace(floor, exit_position=(1.25, 6.0, 0.25))),
            bag=BagProfile(1, {11002: BagItem(5, False, pickup_bound=True)}),
            combat=combat,
            accounts=PARTY_ACCOUNTS,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True, recovery_cast_ms=6000),
        ) as (web, game):
            web.clock = lambda: now
            barrier = Barrier(6)
            tickets = [self.ticket(web, key)[1] for key in PARTY_ACCOUNTS.values()]

            def reconnect(role):
                with self.connect(game, tickets[role - 1]) as client:
                    self.take(client, 10003)
                    barrier.wait(timeout=5)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.wait_fields(client, 12354), {1: 0, 2: role})
                    assignment = self.wait_fields(client, 10954)
                    self.assertEqual((assignment[1], assignment[2]), (SOURCE, source.instance))
                    self.assertEqual(tuple(unpack("<f", assignment[tag])[0] for tag in (6, 7, 8)), safe)

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(reconnect, origins))
            for role in origins:
                account = f"user{role - 1}"
                saved = game.role(account, role)
                self.assertEqual((saved["scene_class"], saved["scene_instance"]), (SOURCE, source.instance))
                self.assertEqual(tuple(saved[axis] for axis in "xyz"), safe)
                self.assertEqual(saved["ground_profile"], current_source.ground_profile)
                self.assertIsNone(game.group_copy_result(account, role))
            with web.transaction() as db:
                self.assertEqual(db.scalars(select(visits.Visit.character_id)).all(), [])
                self.assertEqual(db.scalars(select(visits.RoomOwner.instance)).all(), [])
                self.assertEqual(db.scalars(select(visits.InstanceCounter.last_id)).one(), 38)

    def test_offline_completion_keeps_rooms_and_repeated_actor_ids_separate(self):
        """Keep four target states and two sets of receipts independent across reconnection."""
        target = 9210
        attack = integer(1, 9212) + integer(2, target)
        floor_target = {"scene_class": 91, "server_id": target, "hp": 3, "shared_respawn_ms": 60000}
        with self.two_live_parties(named=False, floor_target=floor_target) as (web, game, clients, _, origins):
            source, room, floor = (game.scenes[key] for key in (SOURCE, DESTINATION, 91))
            for role, instance in ((2, 37), (3, 37), (5, 38)):
                self.assertTrue(game.transfer_role(f"user{role - 1}", role, floor.class_id))
                self.assign(clients[role], replace(floor, instance=instance))
            clients[3].socket.shutdown(socket.SHUT_RDWR)
            deadline = monotonic() + 3
            while 3 in game.team_peers() and monotonic() < deadline:
                sleep(0.01)
            self.assertNotIn(3, game.team_peers())

            def hp(scene, instance):
                """Read the shared actor belonging to one exact room and floor."""
                ((_, _, state),) = game.shared_target_snapshot(game.visit_room(instance, scene_class=scene.class_id))
                return state.hp

            for role in (2, 5):
                clients[role].send(12890, attack)
                self.assertEqual(self.wait_fields(clients[role], 10672)[2], 2)
            self.assertEqual([hp(room, 37), hp(room, 38), hp(floor, 37), hp(floor, 38)], [1, 1, 2, 2])
            clients[1].send(12890, attack)
            for role in (1, 2):
                self.assertEqual(self.wait_fields(clients[role], 11977)[1], 1)
                self.wait_fields(clients[role], 10408)
            self.assertEqual([hp(room, 37), hp(room, 38), hp(floor, 37), hp(floor, 38)], [0, 1, 2, 2])
            self.assertEqual(game.group_copy_result("user2", 3)["status"], "cleared")
            for role in (4, 5, 6):
                self.assertEqual(game.group_copy_result(f"user{role - 1}", role)["status"], "active")
                self.assertNotIn(11977, dict(self.replies(clients[role])))
            with web.transaction() as db:
                first, second = game.visit_room(37), game.visit_room(38)
                self.assertTrue(copy_rewards.claimed(db, first, 1))
                self.assertTrue(copy_rewards.claimed(db, first, 2))
                self.assertTrue(all(not copy_rewards.claimed(db, second, role) for role in (4, 5, 6)))
            for role in (1, 2):
                clients[role].send(10449)
                self.assign(clients[role], source)

        _, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
        combat = combat | {"targets": [*combat["targets"], floor_target]}
        with self.serve(
            source,
            extra_scenes=(room, floor),
            bag=BagProfile(1, {11002: BagItem(5, False, pickup_bound=True)}),
            combat=combat,
            accounts=PARTY_ACCOUNTS,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game):
            web.clock = lambda: 1020
            with self.connect(game, self.ticket(web, PARTY_ACCOUNTS["user2"])[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, 3))
                self.assign(client, source)
                saved = game.role("user2", 3)
                self.assertEqual(tuple(saved[key] for key in "xyz"), origins[3])
                self.assertEqual((saved["scene_class"], saved["scene_instance"]), (source.class_id, source.instance))
            for role in (4, 5, 6):
                saved = game.role(f"user{role - 1}", role)
                self.assertEqual(saved["scene_instance"], 38)
                self.assertEqual(game.group_copy_result(f"user{role - 1}", role)["status"], "active")
            with web.transaction() as db:
                self.assertIsNone(visits.current(db, 3))
                self.assertTrue(all(not copy_rewards.claimed(db, game.visit_room(38), role) for role in (4, 5, 6)))
            self.assertEqual([hp(room, 37), hp(room, 38), hp(floor, 37), hp(floor, 38)], [0, 1, 2, 2])
            with ExitStack() as stack:
                live = {}
                for role in (4, 5, 6):
                    client = stack.enter_context(
                        self.connect(game, self.ticket(web, PARTY_ACCOUNTS[f"user{role - 1}"])[1])
                    )
                    live[role] = client
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assign(client, replace(floor if role == 5 else room, instance=38))
                live[4].send(12890, attack)
                for role, client in live.items():
                    self.assertEqual(self.wait_fields(client, 11977)[1], 1)
                    self.wait_fields(client, 10408)
                self.assertEqual([hp(room, 37), hp(room, 38), hp(floor, 37), hp(floor, 38)], [0, 0, 2, 2])
                with web.transaction() as db:
                    old_room, new_room = game.visit_room(37), game.visit_room(38)
                    self.assertTrue(copy_rewards.claimed(db, old_room, 1))
                    self.assertTrue(copy_rewards.claimed(db, old_room, 2))
                    self.assertTrue(all(not copy_rewards.claimed(db, old_room, role) for role in (4, 5, 6)))
                    self.assertTrue(all(not copy_rewards.claimed(db, new_room, role) for role in (1, 2, 3)))
                    self.assertTrue(all(copy_rewards.claimed(db, new_room, role) for role in (4, 5, 6)))

    def test_instance_audio_isolated_across_two_live_parties(self):
        """Keep both talkers and listeners in their own visit through a group victory."""
        with self.two_live_parties(named=False) as (web, game, clients, tokens, _):

            def signal(role, body=None, status=200):
                """Read or publish a synthetic signal in the selected character's visit."""
                method = "POST" if body is not None else "GET"
                code, data = request(web.server_port, method, SIGNAL, tokens[role], body)
                self.assertEqual(code, status, data)
                return data

            for role in clients:
                status, _ = request(
                    web.server_port, "POST", "/world/enter", tokens[role], {"character_id": role, "locale": "EN"}
                )
                self.assertEqual(status, 200)
                option = {"receive_only": True} if role in (3, 6) else {"enabled": True}
                self.assertEqual(signal(role, option), ENABLED)
            for role in (1, 4, 2, 5):
                self.assertEqual(signal(role, SAMPLE, 201), {"status": "sent"})
            for first in (1, 4):
                for role in (first, first + 1, first + 2):
                    expected = [SAMPLE | {"sender_id": i} for i in (first, first + 1) if i != role]
                    self.assertEqual(signal(role)["samples"], expected)
            clients[1].send(12890, integer(1, 9212) + integer(2, 9210))
            self.assertEqual(self.wait_fields(clients[1], 11977)[1], 1)
            for role in (1, 2, 3):
                self.assertEqual(signal(role, status=409), INACTIVE)
            self.assertEqual(signal(4, SAMPLE, 201), {"status": "sent"})
            self.assertEqual([frame["sender_id"] for frame in signal(6)["samples"]], [4, 5, 4])
            with web.transaction(write=True) as db:
                member = local_party.party_for(db, 6)
                local_party.leave(db, 6, member["id"], member["membership_id"])
                local_party.join(db, 6, member["id"])
            self.assertEqual(signal(6, status=409), INACTIVE)
            self.assertEqual(signal(6, {"receive_only": True}, 409), INACTIVE)

    def check_two_live_parties(self, *, named, renew=False):
        """Exercise transfers, rewards and individual exits after group admission."""
        with self.two_live_parties(named=named, renew=renew) as (web, game, clients, _, origins), ExitStack() as stack:
            source, room, floor = (game.scenes[key] for key in (SOURCE, DESTINATION, 91))
            with web.transaction() as db:
                party = local_party.party_for(db, 4)["id"]
            if renew:
                with web.transaction(write=True) as db:
                    membership = local_party.party_for(db, 6)
                    local_party.leave(db, 6, party, membership["membership_id"])
                    local_party.join(db, 6, party)
                peers = game.team_peers()
                with web.transaction() as db:
                    self.assertEqual(set(game.copy_signal_members(db, peers, 4, party)), {4, 5})
            self.assertTrue(game.transfer_role("user3", 4, floor.class_id))
            self.assign(clients[4], replace(floor, instance=38))
            self.assertTrue(game.transfer_role("user4", 5, floor.class_id))
            self.assign(clients[5], replace(floor, instance=38))
            peers = game.team_peers()
            self.assertIs(peers[4][1].scene, peers[5][1].scene)
            item = game.spawn_bag_drop("user3", 4, 11002, 1, party=True)
            self.assertIsNotNone(item)
            with web.transaction() as database:
                drop = database.get(Drop, item)
                self.assertEqual((drop.scene_class, drop.scene_instance), (91, 38))
            if renew:
                self.check_floor_departure(web, game, clients, item, party, source, origins, room.copy_deadline)
                return
            self.assertTrue(game.transfer_role("user3", 4, room.class_id))
            self.assign(clients[4], replace(room, instance=38))
            receipts_at_result = {}
            original = GameHandler.write_reply

            def observe_result(handler, message, body, **kwargs):
                """Read committed receipts at the point the result reaches the socket."""
                if message == 11977 and not named:
                    role_id = handler.role_id
                    with web.transaction() as db:
                        root = game.assigned_copy(db, handler.scene_player.role)
                        receipts_at_result[role_id] = copy_rewards.claimed(db, root, role_id)
                return original(handler, message, body, **kwargs)

            stack.enter_context(patch.object(GameHandler, "write_reply", observe_result))
            for leader in (1, 4):
                self.assertEqual(game.group_copy_result(f"user{leader - 1}", leader)["status"], "active")
                clients[leader].send(12890, integer(1, 9212) + integer(2, 9210))
                for role in range(leader, leader + 3):
                    outcome = self.wait_fields(clients[role], 11977)
                    self.assertEqual((outcome[1], outcome[2]), (1, room.class_id))
                    if not named:
                        self.wait_fields(clients[role], 10408)
                        recipient = web.account_for_session(f"user{role - 1}")
                        self.assertEqual(
                            game.claim_group_copy_reward(recipient, role)[1]["error"], "group_copy_reward_claimed"
                        )
                if leader == 1:
                    for role in (4, 5, 6):
                        self.assertNotIn(11977, dict(self.replies(clients[role])))
            if not named:
                self.assertEqual(receipts_at_result, dict.fromkeys(clients, True))
            for role, client in clients.items():
                client.send(10449)
                self.assign(client, source)
                saved = game.role(f"user{role - 1}", role)
                self.assertEqual(tuple(saved[axis] for axis in "xyz"), origins[role])
                with web.transaction() as db:
                    self.assertIsNone(visits.current(db, role))

    def check_floor_departure(self, web, game, clients, item, party, source, origins, deadline):
        """Keep personal exits available after a membership change and timeout."""
        with web.transaction(write=True) as db:
            membership = local_party.party_for(db, 5)
            local_party.leave(db, 5, party, membership["membership_id"])
            local_party.join(db, 5, party)
        clients[5].send(13032, fixture.position((7.5, 8, 9)))
        self.replies(clients[5])
        with self.subTest(action="walk"):
            self.assertEqual(game.role("user4", 5)["x"], 7)
        clients[5].send(10483, integer(1, item))
        self.replies(clients[5])
        with self.subTest(action="pickup"), web.transaction() as db:
            self.assertIsNotNone(db.get(Drop, item))
        with patch("pwm.game.global_ground_items.choice", return_value=4) as draw:
            clients[4].send(10483, integer(1, item))
            self.replies(clients[4])
            draw.assert_called_once_with([4])
        with web.transaction() as db:
            self.assertIsNone(db.get(Drop, item))
        self.assertEqual(game.group_copy_result("user0", 1)["status"], "active")
        clients[4].send(13032, fixture.position((7.5, 8, 9)))
        self.replies(clients[4])
        self.assertEqual(game.role("user3", 4)["x"], 7.5)
        web.clock = lambda: deadline
        outcome = self.wait_fields(clients[4], 11977)
        self.assertEqual((outcome[1], outcome[2]), (0, DESTINATION))
        clients[4].send(13032, fixture.position((8, 8, 9)))
        self.replies(clients[4])
        self.assertEqual(game.role("user3", 4)["x"], 7.5)
        departed, _ = game.team_peers()[5]
        departed.sync_scene_players()
        self.assertFalse(departed.group_copy_timeout_due(deadline))
        self.assertNotIn(11977, dict(self.replies(clients[5])))
        clients[5].send(10449)
        self.assign(clients[5], source)
        restored = game.role("user4", 5)
        self.assertEqual(tuple(restored[key] for key in "xyz"), origins[5])
        clients[4].send(10449)
        self.assign(clients[4], source)
        restored = game.role("user3", 4)
        self.assertEqual(tuple(restored[key] for key in "xyz"), origins[4])

    def test_server_transfer_returns_group_members_to_their_personal_origin(self):
        """Keep the recorded entrance across floor transfers and use it on a server-directed exit."""
        accounts = fixture.ACCOUNTS | {"third": "third-group-transfer-return-test-key"}
        roster = (1, 2, 3)
        source = Scene(SOURCE, (0, 0, 0), phoenix_readiness=True, phoenix_admission_roles=roster, party_floors=(91,))
        floor = Scene(91, (7, 8, 9), exit_to=SOURCE)
        other = Scene(12, (10, 11, 12))
        room, combat = test_phoenix_deadline.PhoenixDeadlineTest.timed_room()
        entries = tuple(zip(accounts, roster, strict=True))
        origins = {role: (role * 1.25, 2.5, 3.75) for role in roster}
        with (
            self.serve(
                source,
                extra_scenes=(room, floor, other),
                combat=combat,
                accounts=accounts,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            ExitStack() as stack,
        ):
            web.clock = lambda: 1000
            clients = {}
            for role, key in zip(roster, accounts.values(), strict=True):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                clients[role] = client
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"Transfer{role}"), role)
                self.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(13032, fixture.position(origins[role]))
                self.replies(client)
            with web.transaction(write=True) as db:
                party = local_party.create(db, roster[0])
                for role in roster[1:]:
                    local_party.join(db, role, party)
            for index, command in enumerate((OPEN, ANSWER, ANSWER)):
                client = clients[index + 1]
                client.send(command, OPEN_PAYLOAD)
                if index < 2:
                    self.assertIn(11354, dict(self.replies(client)))
            for client in clients.values():
                self.assign(client, room)
            account, role = entries[0]
            self.assertTrue(game.transfer_role(account, role, floor.class_id))
            self.assign(clients[role], replace(floor, instance=room.instance))
            self.assertTrue(game.transfer_role(account, role, source.class_id))
            self.assign(clients[role], source)
            self.assertEqual(tuple(game.role(account, role)[axis] for axis in "xyz"), origins[role])
            with web.transaction() as db:
                self.assertIsNone(visits.current(db, role))
            account, role = entries[1]
            before = game.role(account, role)
            self.assertFalse(game.transfer_role(account, role, other.class_id))
            with self.assertRaises(IntegrityError):
                game.persist_scene_entry(account, before, source, position=source.spawn)
            self.assertEqual(game.role(account, role), before)
            with web.transaction() as db:
                self.assertEqual(tuple(visits.current(db, role)[axis] for axis in "xyz"), origins[role])
            self.assertTrue(game.transfer_role(account, role, source.class_id))
            self.assign(clients[role], source)
            self.assertEqual(tuple(game.role(account, role)[axis] for axis in "xyz"), origins[role])

    def test_native_copy_voice_stops_at_the_deadline(self):
        self.check_instance_voice(victory=False)

    def test_native_copy_voice_stops_on_victory(self):
        self.check_instance_voice(victory=True)

    def test_native_copy_voice_excludes_party_member_outside_copy_roster(self):
        """Restrict instance voice to the native Phoenix roster without profiled doors."""
        self.check_instance_voice(victory=False, check_visitor=True)

    def check_voice_block_in_both_rooms(self, clients, signal, received):
        """Keep both rooms audible to a third participant across a TCP block and unblock."""
        listen = {"receive_only": True}
        self.assertEqual(signal(2, path=PARTY_SIGNAL, body=listen), ENABLED)
        for path in (SIGNAL, PARTY_SIGNAL):
            self.assertEqual(signal(3, path=path, body=listen), ENABLED)
            signal(1, path=path, body=SAMPLE, status=201)
        clients[2].send(10707, integer(1, 1))
        self.assertIn(11112, dict(self.replies(clients[2])))
        during_block = {"samples": [110] * 64}
        for path in (SIGNAL, PARTY_SIGNAL):
            signal(1, path=path, body=during_block, status=201)
        clients[2].send(12099, integer(1, 1))
        self.assertIn(10141, dict(self.replies(clients[2])))
        for path in (SIGNAL, PARTY_SIGNAL):
            self.assertEqual(signal(2, path=path), ENABLED)
            self.assertEqual(
                signal(3, path=path)["samples"],
                [
                    SAMPLE | {"sender_id": 1},
                    during_block | {"sender_id": 1},
                ],
            )
            signal(1, path=path, body=SAMPLE, status=201)
            self.assertEqual(signal(2, path=path), received)

    def check_instance_voice(self, *, victory, check_visitor=False):
        """Deliver frames only to newly opted-in roles in a confirmed native copy.

        Args:
            victory: End the copy by victory instead of reaching the deadline.
            check_visitor: Check an ordinary party member outside the admitted roster.
        """
        roster = (1, 2, 3)
        source = Scene(SOURCE, (0, 0, 0), phoenix_readiness=True, phoenix_admission_roles=roster)
        target, deadline = 9310, 1100
        copy = Scene(
            DESTINATION,
            source.spawn,
            instance=37,
            exit_to=SOURCE,
            copy_progress=True,
            copy_deadline=deadline,
            npcs=(SceneNpc(target, 9311, source.spawn, 1, 2),),
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9312, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": DESTINATION, "server_id": target, "hp": 1, "shared_respawn_ms": 60_000}],
        }
        accounts = fixture.ACCOUNTS | {"third": "third-tcp-instance-signal-test-key"}
        participant_keys = tuple(accounts.values())
        if check_visitor:
            accounts["visitor"] = "visitor-tcp-instance-signal-test-key"
        factory = partial(GlobalGameServer, scene_players=True)
        with (
            self.serve(
                source,
                extra_scenes=(copy,),
                combat=combat,
                accounts=accounts,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=factory,
            ) as (web, game),
            ExitStack() as stack,
        ):
            now = 1000
            web.clock = lambda: now
            clients, tokens = {}, {}

            def signal(role, *, path=SIGNAL, body=None, status=200):
                """Call the voice route as the matching HTTP session."""
                result, reply = request(web.server_port, "GET" if body is None else "POST", path, tokens[role], body)
                self.assertEqual(result, status, reply)
                return reply

            def admit(expected):
                """Complete the authored native ready check and acknowledge every arrival."""
                for role, opcode in zip(roster, (OPEN, ANSWER, ANSWER), strict=True):
                    clients[role].send(opcode, OPEN_PAYLOAD)
                    if role != roster[-1]:
                        self.assertIn(11354, dict(self.replies(clients[role])))
                for client in clients.values():
                    self.assign(client, expected)

            def enter(role, key):
                """Create the TCP role and select it for HTTP without entering the copy."""
                token, ticket = self.ticket(web, key)
                tokens[role] = token
                client = clients[role] = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"NativeVoice{role}"), role)
                self.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                self.replies(client)
                self.assertEqual(signal(role, status=409), {"error": "enter_world_first"})
                status, selected = request(
                    web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                )
                self.assertEqual(status, 200, selected)

            for role, key in zip(roster, participant_keys, strict=True):
                enter(role, key)
            with closing(web.connect()) as database, database:
                party = local_party.create(database, roster[0])
                for role in roster[1:]:
                    local_party.join(database, role, party)

            self.assertEqual(signal(1, status=409), INACTIVE)
            admit(copy)
            for role in roster:
                self.assertEqual(signal(role), MUTED)
            self.assertEqual(signal(1, body={"enabled": True}), ENABLED)
            self.assertEqual(signal(2, body={"receive_only": True}), ENABLED)
            self.assertEqual(signal(1, body=SAMPLE, status=201), {"status": "sent"})
            received = ENABLED | {"samples": [SAMPLE | {"sender_id": 1}]}
            self.assertEqual(signal(2), received)
            self.assertEqual(signal(3), MUTED)
            if check_visitor:
                visitor = 4
                enter(visitor, accounts["visitor"])
                with closing(web.connect()) as database, database:
                    local_party.join(database, visitor, party)
                self.assertFalse(game.transfer_role("visitor", visitor, copy.class_id))
                self.assertEqual(game.role("visitor", visitor)["scene_class"], SOURCE)
                self.assertEqual(signal(1, path=PARTY_SIGNAL, body={"enabled": True}), ENABLED)
                self.assertEqual(signal(visitor, path=PARTY_SIGNAL, body={"receive_only": True}), ENABLED)
                self.assertEqual(signal(1, path=PARTY_SIGNAL, body=SAMPLE, status=201), {"status": "sent"})
                self.assertEqual(signal(visitor, path=PARTY_SIGNAL), received)
                self.assertEqual(signal(visitor, status=409), INACTIVE)
                self.assertEqual(signal(visitor, body={"enabled": True}, status=409), INACTIVE)
                self.assertEqual(signal(visitor, body=SAMPLE, status=409), INACTIVE)

                self.check_voice_block_in_both_rooms(clients, signal, received)
                return

            for client in clients.values():
                client.send(10449)
                self.assign(client, source)
            self.assertEqual(signal(1, status=409), INACTIVE)
            now += WINDOW_SECONDS + RETRY_BUFFER_SECONDS
            admit(replace(copy, instance=38))
            for role in (1, 2):
                self.assertEqual(signal(role), MUTED)
            self.assertEqual(signal(1, body=SAMPLE, status=409), {"error": "group_signal_disabled"})
            self.assertEqual(signal(1, body={"enabled": True}), ENABLED)
            self.assertEqual(signal(2, body={"receive_only": True}), ENABLED)

            now = deadline - 1
            self.assertEqual(signal(1, body=SAMPLE, status=201), {"status": "sent"})
            self.assertEqual(signal(2), received)
            if victory:
                clients[1].send(12890, integer(1, 9312) + integer(2, target))
                self.assertEqual(self.wait_fields(clients[1], 11977)[1], 1)
            else:
                now = deadline
            for role in (1, 2):
                self.assertEqual(signal(role, status=409), INACTIVE)
            self.assertEqual(signal(1, body=SAMPLE, status=409), INACTIVE)
