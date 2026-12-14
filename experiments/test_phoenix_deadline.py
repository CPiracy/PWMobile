"""Exercise the deadline of an authored Phoenix instance through native ready checks."""

from contextlib import ExitStack, closing
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene, SceneNpc
from global_phoenix import ANSWER, DESTINATION, OPEN, OPEN_PAYLOAD, SOURCE
from global_wire import integer, scalar_fields
import local_party
import test_global_game as fixture
import test_global_practice as practice_fixture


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
        copy = Scene(DESTINATION, (0, 0, 0), instance=37, exit_to=SOURCE, exit_position=(1, 0, 0),
                     copy_progress=True, copy_deadline=deadline, npcs=(SceneNpc(target, 9202, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                         "damage": 1, "radius": 3, "cooldown_ms": 1000}],
            "targets": [{"scene_class": DESTINATION, "server_id": target, "hp": 1, "shared_respawn_ms": 60_000}],
        }
        accounts = fixture.ACCOUNTS | {"third": "third-synthetic-phoenix-deadline-key"}
        options = dict(accounts=accounts, extra_scenes=(copy,), combat=combat, starting_stats=fixture.LAB_STARTING_STATS,
                       game_factory=partial(GlobalGameServer, scene_players=True))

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
