"""Verify the real Resolve Master HP through the ordinary Global listener."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians
import test_global_game as fixture

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields


class ResolveMasterHealthTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_book_health_is_atomic_and_restored_without_healing(self):
        resolve = {
            "item_id": 8000,
            "luck_bonus": 1,
            "max_hp_bonus": 37,
            "upgrade": {"item_id": 8108, "quantity": 2, "luck_bonus": 2, "silver_cost": 1000, "max_hp_bonus": 75},
        }
        bag = {"slots": 2, "items": {"8000": {"max_stack": 1, "bound": True}, "8108": {"max_stack": 99, "bound": True}}}
        factory = partial(GlobalGameServer, sacred_books={"1": resolve})
        serve = partial(self.serve, bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
        request = integer(1, 1)
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as database,
            ):
                if not restored:
                    role = game.create_role(
                        "local", "ResolveMasterHealth", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131]
                    )["id"]
                    self.assertTrue(game.grant_item("local", role, 8000, 1))
                    self.assertTrue(game.grant_item("local", role, 8108, 2))
                    with database:
                        database.execute(
                            "UPDATE global_role_stats SET level = 55, hp = 5, max_hp = 100 WHERE character_id = ?",
                            (role,),
                        )
                        save_wallet_balance(database, role, SILVER_COIN, 1000)
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=55, config={587: 0, 1461: 1})
                client.send(10276, integer(1, 1))
                if restored:
                    self.assert_health(client, self.replies(client), 175, 2)
                    before = tuple(database.iterdump())
                    client.send(12604, request)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)
                    continue
                self.replies(client)
                client.send(11657, request)
                self.assert_health(client, self.replies(client), 137, 1)
                database.execute("""
                    CREATE TRIGGER skip_book_health BEFORE UPDATE OF max_hp ON global_role_stats
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(database.iterdump())
                client.send(12604, request)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                database.execute("DROP TRIGGER skip_book_health")
                client.send(12604, request)
                self.assert_health(client, self.replies(client), 175, 2)
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT hp, max_hp FROM global_role_stats WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    ),
                    (5, 175),
                )
                self.assertEqual(
                    database.execute(
                        "SELECT COUNT(*) FROM global_bag WHERE character_id = ? AND item_id = 8108",
                        (role,),
                    ).fetchone()[0],
                    0,
                )

    def test_existing_rank_two_is_credited_once_when_enabling_health(self):
        """Apply the full R2 effect to an earlier saved rank and leave zero HP intact."""
        legacy = {
            "item_id": 8000,
            "luck_bonus": 1,
            "upgrade": {"item_id": 8108, "quantity": 2, "luck_bonus": 2, "silver_cost": 1000},
        }
        enabled = legacy | {"max_hp_bonus": 37, "upgrade": legacy["upgrade"] | {"max_hp_bonus": 75}}
        bag = {"slots": 2, "items": {"8000": {"max_stack": 1, "bound": True}, "8108": {"max_stack": 99, "bound": True}}}
        serve = partial(self.serve, bag=bag, starting_stats=fixture.LAB_STARTING_STATS)
        with (
            serve(game_factory=partial(GlobalGameServer, sacred_books={"1": legacy})) as (web, game),
            closing(web.connect()) as database,
        ):
            role = game.create_role("local", "EarlierResolve", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            database.execute("ALTER TABLE global_sacred_books DROP COLUMN applied_max_hp")
            database.execute("INSERT INTO global_sacred_books (character_id, book_id, rank) VALUES (?, 1, 2)", (role,))
            database.execute("UPDATE global_role_stats SET hp = 0, max_hp = 100 WHERE character_id = ?", (role,))
        factory = partial(GlobalGameServer, sacred_books={"1": enabled})
        for attempt in range(2):
            with (
                self.subTest(boot=attempt),
                serve(game_factory=factory) as (web, _),
                closing(web.connect()) as database,
            ):
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT hp, max_hp FROM global_role_stats WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    ),
                    (0, 175),
                )
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT rank, applied_max_hp FROM global_sacred_books WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    ),
                    (2, 75),
                )

    def assert_health(self, client, replies, maximum, luck):
        """Check the live update and the separately requested role view."""
        live = [dict(scalar_fields(body)) for message, body in replies if message == 12432]
        self.assertIn((5, maximum, luck), [(row.get(2), row.get(5), row.get(55)) for row in live])
        client.send(12356)
        stats = dict(scalar_fields(dict(self.replies(client))[10333]))
        tags = dict(scalar_fields(stats[1]))
        self.assertEqual((tags[6], tags[7], tags[104]), (5, maximum, luck))
