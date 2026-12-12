"""Exercise the Rune rank button on a prepared pair of real card IDs."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer, scalar_fields
import test_authored_meridians
import test_global_game as fixture


class NativeRuneRankTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    ticket = fixture.GlobalGameTest.ticket
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_consumes_one_unequipped_duplicate_and_restores_rank(self):
        """Apply one valid command and restore the equipment layout after restart."""
        target, material = 410001, 410002
        profile = {"role_id": 1, "guid": target, "card_id": 1, "slots": [0],
                   "rank_material_guid": material}
        serve = partial(self.serve, game_factory=partial(GlobalGameServer, card_formations=profile),
                        starting_stats=fixture.LAB_STARTING_STATS)
        rank = integer(1, 4) + integer(2, target)
        request = rank + integer(3, material)
        for restored in (False, True):
            with (serve() as (web, game),
                  self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                  closing(web.connect()) as database):
                if not restored:
                    role = game.create_role("local", "HarpyRune", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    with database:
                        database.execute("UPDATE global_role_stats SET level = 145 WHERE character_id = ?", (role,))
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=145, config={587: 0, 1306: 1})
                client.send(10276, integer(1, 1))
                self.assert_runes(self.replies(client), {target: 1} if restored else {target: 0, material: 0},
                                  equipped=target if restored else 0)
                if restored:
                    before = tuple(database.iterdump())
                    client.send(10498, request)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)
                    continue
                client.send(10498, integer(1, 0) + integer(2, target) + integer(4, 0) * 2)
                self.assert_runes(self.replies(client), {target: 0, material: 0}, equipped=target, sync=4)
                for invalid in (rank, rank + integer(3, target), request + integer(3, material)):
                    before = tuple(database.iterdump())
                    client.send(10498, invalid)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)
                database.execute("""
                    CREATE TRIGGER skip_rune_rank BEFORE INSERT ON global_card_formation_rank
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(database.iterdump())
                client.send(10498, request)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                database.execute("DROP TRIGGER skip_rune_rank")
                client.send(10498, integer(3, material) + rank)
                self.assert_runes(self.replies(client), {target: 1}, equipped=target, sync=1)

    def assert_runes(self, replies, ranks, *, equipped, sync=0):
        """Check the card pack, current position, and update kind."""
        payload = dict(replies)[11656]
        fields = list(scalar_fields(payload))
        cards = [dict(scalar_fields(value)) for tag, value in fields if tag == 1]
        self.assertEqual({card[1]: card[3] for card in cards}, ranks)
        self.assertEqual({card[2] for card in cards}, {1})
        array = dict(fields)[2]
        self.assertEqual(list(scalar_fields(array)), [(1, equipped)] + [(1, 0)] * 5)
        self.assertEqual(dict(fields)[5], sync)
