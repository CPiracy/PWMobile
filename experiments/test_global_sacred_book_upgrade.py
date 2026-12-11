"""Verify an authored Sacred Book rank increase through the Global listener."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer, scalar_fields
import test_global_game as fixture


FIRST, SECOND = 872002, 872001
FIRST_ITEM, SECOND_ITEM, MATERIAL = 872101, 872102, 872201
BOOKS = {
    str(FIRST): {
        "item_id": FIRST_ITEM, "luck_bonus": 11,
        "upgrade": {"item_id": MATERIAL, "quantity": 3, "luck_bonus": 29},
    },
    str(SECOND): {"item_id": SECOND_ITEM, "luck_bonus": 14},
}
BAG = {"slots": 4, "items": {str(item): {"max_stack": 2, "bound": True}
                             for item in (FIRST_ITEM, SECOND_ITEM, MATERIAL)}}


class GlobalSacredBookUpgradeTest(unittest.TestCase):
    """Run the authored one-rank upgrade using real Global TCP frames."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_book_upgrade_requires_its_active_id_and_spends_materials_once(self):
        """Check rank pairs, the effective bonus, rollback, repeat and restart."""
        factory = partial(GlobalGameServer, sacred_books=BOOKS)
        serve = partial(self.serve, bag=BAG, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
        first_request = integer(1, FIRST)
        ordinary = [(1, SECOND), (1, FIRST), (2, 1), (2, 1)]
        upgraded = [(1, SECOND), (1, FIRST), (2, 1), (2, 2)]

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternScholar")
                self.read_scene(client, role, config={587: 0, 1461: 1})
                for item, amount in ((FIRST_ITEM, 1), (SECOND_ITEM, 1), (MATERIAL, 2)):
                    self.assertTrue(game.grant_item("local", role, item, amount))
                client.send(12604, first_request)
                self.flush_commands(client)

                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(3)]
                self.assertEqual([(stack[1], stack[4]) for stack in stacks],
                                 [(FIRST_ITEM, 1), (SECOND_ITEM, 1), (MATERIAL, 2)])
                self.assertEqual(self.take_body(client, 12638), b"")
                self.take(client, 12432)

                before = tuple(database.iterdump())
                for payload in (first_request, integer(1, FIRST_ITEM), integer(1, stacks[0][2]),
                                first_request * 2, b"\x08\x80", integer(2, FIRST)):
                    with self.subTest(payload=payload.hex()):
                        client.send(12604, payload)
                        self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                client.send(11657, first_request)
                self.assertEqual(self.take(client, 12638, repeated=True), [(1, FIRST), (2, 1)])
                self.assertEqual(self.take(client, 12432)[55], 11)
                client.send(11657, integer(1, SECOND))
                self.assertEqual(self.take(client, 12638, repeated=True), ordinary)
                self.assertEqual(self.take(client, 12432)[55], 25)
                before = tuple(database.iterdump())
                client.send(12604, first_request)
                client.send(12604, integer(1, SECOND))
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                self.assertTrue(game.grant_item("local", role, MATERIAL, 2))
                added = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual((added[1], added[4]), (MATERIAL, 2))
                with database:
                    database.execute("""
                        CREATE TRIGGER reject_book_rank BEFORE UPDATE ON global_sacred_books
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before = tuple(database.iterdump())
                client.send(12604, first_request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    database.execute("DROP TRIGGER reject_book_rank")

                client.send(12604, first_request)
                cleared, remaining = (self.take(client, 10408) for _ in range(2))
                self.assertEqual((cleared[2], dict(scalar_fields(cleared[3]))[4]), (2, 0))
                self.assertEqual((remaining[2], dict(scalar_fields(remaining[3]))), (3, added | {4: 1}))
                self.assertEqual(self.take(client, 12638, repeated=True), upgraded)
                self.assertEqual(self.take(client, 12432)[55], 43)
                client.send(12356)
                self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[104], 43)
                committed = tuple(database.iterdump())
                client.send(12604, first_request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), committed)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config={587: 0, 1461: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                actual = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(3)]
                self.assertEqual(actual, stacks[:2] + [added | {4: 1}])
                self.assertEqual(self.take(client, 12638, repeated=True), upgraded)
                self.assertEqual(self.take(client, 12432)[55], 43)
