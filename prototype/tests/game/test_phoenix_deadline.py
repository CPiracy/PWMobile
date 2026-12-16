"""Exercise the deadline of an authored Phoenix instance through native ready checks."""

import unittest
from contextlib import ExitStack, closing
from functools import partial
from threading import Event, local
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_party import CHANGE_LEADER
from pwm.game.global_phoenix import (
    ANSWER,
    DESTINATION,
    OPEN,
    OPEN_PAYLOAD,
    RETRY_BUFFER_SECONDS,
    SOURCE,
    WINDOW_SECONDS,
)
from pwm.protocol.global_wire import integer, scalar_fields


class PhoenixDeadlineTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_deadline_blocks_new_admission_and_preserves_a_saved_win(self):
        roster = (1, 2, 3)
        source = Scene(SOURCE, (0, 0, 0), phoenix_readiness=True, phoenix_admission_roles=roster)
        deadline, target, skill = 1100, 9200, 9201
        copy = Scene(
            DESTINATION,
            (0, 0, 0),
            instance=37,
            exit_to=SOURCE,
            exit_position=(1, 0, 0),
            copy_progress=True,
            copy_deadline=deadline,
            npcs=(SceneNpc(target, 9202, (1, 0, 0), 1, 2),),
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": DESTINATION, "server_id": target, "hp": 1, "shared_respawn_ms": 60_000}],
        }
        accounts = fixture.ACCOUNTS | {"third": "third-synthetic-phoenix-deadline-key"}
        options = dict(
            accounts=accounts,
            extra_scenes=(copy,),
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        )

        def verify_ready(packets, states):
            ready = [list(scalar_fields(body)) for message, body in packets if message == 11354]
            self.assertEqual(len(ready), 1)
            self.assertEqual([value for field, value in ready[0] if field == 1], list(roster))
            self.assertEqual([value for field, value in ready[0] if field == 2], states)

        def ready_round(client, command, states, *, assigned=False):
            client.send(command, OPEN_PAYLOAD)
            packets = {client: self.replies(client)}
            packets.update((peer, self.replies(peer)) for peer in clients if peer is not client)
            for frames in packets.values():
                verify_ready(frames, states)
                assignments = [dict(scalar_fields(body)) for message, body in frames if message == 10954]
                if assigned:
                    self.assertEqual([(fields[1], fields[2]) for fields in assignments], [(DESTINATION, 37)])
                else:
                    self.assertEqual(assignments, [])

        def result(client):
            while (packet := client.receive()) is not None:
                message, body = packet
                if message == 11977:
                    return dict(scalar_fields(body))
                if message == 1:
                    client.send(2)
            self.fail("The connection closed before the shared copy result")

        with self.serve(source, **options) as (web, game), ExitStack() as stack:
            now = 1000
            web.clock = lambda: now
            clients = []
            for role, key in zip(roster, accounts.values(), strict=True):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                clients.append(client)
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"CopyDeadline{role}"), role)
                self.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                self.replies(client)
            with closing(web.connect()) as database, database:
                party = local_party.create(database, roster[0])
                for role in roster[1:]:
                    local_party.join(database, role, party)

            leader, member, late = clients
            ready_round(leader, OPEN, [1, 0, 0])
            ready_round(member, ANSWER, [1, 1, 0])
            ready_round(late, ANSWER, [4, 4, 4], assigned=True)
            for client in (leader, member):
                client.send(10276, integer(1, 1))
                self.replies(client)
            leader.send(12890, integer(1, skill) + integer(2, target))
            victory = {1: 1, 2: DESTINATION, 11: 100000}
            self.assertEqual(result(leader), victory)
            self.assertNotIn(11977, dict(self.replies(late)))
            late.send(10276, integer(1, 1))
            self.assertEqual(result(late), victory)
            for client in clients:
                client.send(10449)
                assignment = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((assignment[1], assignment[2]), (SOURCE, 1))
                client.send(10276, integer(1, 1))
                self.replies(client)

            now = deadline - 1
            ready_round(leader, OPEN, [1, 0, 0])
            ready_round(member, ANSWER, [1, 1, 0])
            now = deadline
            ready_round(late, ANSWER, [4, 4, 4])
            now = deadline + 32
            leader.send(OPEN, OPEN_PAYLOAD)
            for client in clients:
                self.assertTrue({10954, 11354}.isdisjoint(dict(self.replies(client))))
            with closing(web.connect()) as database:
                rooms = database.execute("""
                    SELECT scene_class, scene_instance, x, y, z FROM global_roles ORDER BY character_id
                """).fetchall()
                self.assertEqual([tuple(row) for row in rooms], [(SOURCE, 1, 1, 0, 0)] * 3)

    def test_ready_window_can_expire_while_waiting_for_the_sqlite_writer(self):
        """Refuse a late admission and allow a fresh ready check on the same sockets."""
        roster = (1, 2, 3)
        source = Scene(SOURCE, (0, 0, 0), phoenix_readiness=True, phoenix_admission_roles=roster)
        target = 9210
        copy = Scene(
            DESTINATION,
            (0, 0, 0),
            instance=37,
            exit_to=SOURCE,
            copy_progress=True,
            copy_deadline=1100,
            npcs=(SceneNpc(target, 9211, (1, 0, 0), 1, 2),),
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9212, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": DESTINATION, "server_id": target, "hp": 1, "shared_respawn_ms": 60_000}],
        }
        accounts = fixture.ACCOUNTS | {"third": "third-synthetic-phoenix-ready-writer-key"}
        run = partial(
            self.serve,
            source,
            accounts=accounts,
            extra_scenes=(copy,),
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        )

        with run() as (web, game), ExitStack() as stack:
            now = 1000
            web.clock = lambda: now
            clients = []
            for role, key in zip(roster, accounts.values(), strict=True):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                clients.append(client)
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"ReadyWriter{role}"), role)
                self.read_scene(client, role, class_id=SOURCE)
                client.send(10276, integer(1, 1))
                self.replies(client)
            with closing(web.connect()) as database, database:
                party = local_party.create(database, roster[0])
                for role in roster[1:]:
                    local_party.join(database, role, party)

            def until(client, expected):
                """Wait across heartbeats without allowing an early room assignment."""
                while packet := client.receive():
                    opcode, body = packet
                    if opcode == expected:
                        return list(scalar_fields(body))
                    self.assertNotEqual(opcode, 10954)
                    if opcode == 1:
                        client.send(2)
                self.fail(f"Disconnected before packet {expected}")

            def verify_round(states, *, assigned=False, members=roster):
                """Check the ready states and assignments on each original connection."""
                for client in clients:
                    ready = until(client, 11354)
                    self.assertEqual([value for field, value in ready if field == 1], list(members))
                    self.assertEqual([value for field, value in ready if field == 2], states)
                    if assigned:
                        room = dict(until(client, 10954))
                        self.assertEqual((room[1], room[2]), (DESTINATION, 37))
                    self.assertNotIn(10954, dict(self.replies(client)))

            leader, member, last = clients
            leader.send(OPEN, OPEN_PAYLOAD)
            verify_round([1, 0, 0])
            member.send(ANSWER, OPEN_PAYLOAD)
            verify_round([1, 1, 0])
            window_deadline = now + WINDOW_SECONDS
            now = window_deadline - 1
            waiting = Event()
            persisting = local()
            connect, persist = web.connect, game.persist_phoenix_admission

            def traced_persist(*args, **kwargs):
                """Distinguish the admission connection from background work."""
                persisting.active = True
                try:
                    return persist(*args, **kwargs)
                finally:
                    persisting.active = False

            def trace(statement):
                """Signal the exact point where admission attempts the locked write."""
                if statement == "BEGIN IMMEDIATE":
                    waiting.set()

            def traced_connect():
                """Attach the trace only to the transaction for the final ready answer."""
                database = connect()
                if getattr(persisting, "active", False):
                    database.set_trace_callback(trace)
                return database

            with closing(connect()) as writer:
                writer.execute("BEGIN IMMEDIATE")
                with (
                    patch.object(web, "connect", side_effect=traced_connect),
                    patch.object(game, "persist_phoenix_admission", side_effect=traced_persist),
                ):
                    try:
                        last.send(ANSWER, OPEN_PAYLOAD)
                        self.assertTrue(waiting.wait(3))
                        now = window_deadline
                    finally:
                        writer.rollback()
                    verify_round([4, 4, 4])

            with closing(web.connect()) as database:
                rooms = database.execute("SELECT scene_class FROM global_roles ORDER BY character_id").fetchall()
                self.assertEqual([row[0] for row in rooms], [SOURCE] * len(roster))
            last.send(ANSWER, OPEN_PAYLOAD)
            for client in clients:
                self.assertTrue({10954, 11354}.isdisjoint(dict(self.replies(client))))

            leader.send(CHANGE_LEADER, integer(1, 2))
            self.replies(leader)
            with closing(web.connect()) as database:
                self.assertEqual(local_party.party_for(database, 1)["leader_id"], 2)

            now = window_deadline + RETRY_BUFFER_SECONDS
            leader.send(OPEN, OPEN_PAYLOAD)
            for client in clients:
                self.assertTrue({10954, 11354}.isdisjoint(dict(self.replies(client))))
            new_roster = (2, 1, 3)
            member.send(OPEN, OPEN_PAYLOAD)
            verify_round([1, 0, 0], members=new_roster)
            leader.send(ANSWER, OPEN_PAYLOAD)
            verify_round([1, 1, 0], members=new_roster)
            last.send(ANSWER, OPEN_PAYLOAD)
            verify_round([4, 4, 4], assigned=True, members=new_roster)
