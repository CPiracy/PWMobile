"""Verify collection points and explicit manual progression over TCP."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians as meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag, parse_bag
from pwm.game.global_meridians import parse_profile
from pwm.protocol.global_wire import blob, integer

PAGE = 9551
PROFILE = meridians.PROFILE | {"manual_level": 1, "min_role_level": 99, "page_item_id": PAGE}
BAG = {"slots": 4, "items": {"9531": {"max_stack": 99, "bound": True}, "9551": {"max_stack": 999, "bound": True}}}


def snapshot(level, points, mode=2):
    entry = integer(1, 1) + integer(2, level) + integer(3, points) + integer(5, 0) * 50
    return integer(1, mode) + integer(2, 0) + blob(3, entry)


class ManualPagesTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = meridians.AuthoredMeridianTest.replies

    def test_conflicting_costs_and_unknown_pages_are_rejected(self):
        for extra in (
            {"upgrade_cost": 2},
            {"learn_material_id": 9551},
            {"page_item_id": 9531},
            {"page_item_id": 9561},
            {"manual_level": 2},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                parse_profile(PROFILE | extra, parse_bag(BAG))

    def test_collect_then_archive_and_upgrade_with_excess_retained(self):
        serve = partial(
            self.serve,
            bag=BAG,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, meridians=PROFILE),
        )
        learn = integer(1, 1) + integer(2, 1)
        upgrade = integer(1, 2) + integer(2, 1)
        role = None
        overflow = None
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if restored:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                else:
                    role = self.create(client, "CrimsonBook")
                self.read_scene(client, role, level=99 if restored else 1, config=meridians.MERIDIAN_CONFIG)
                client.send(10276, integer(1, 1))
                packets = dict(self.replies(client))
                if restored:
                    self.assertEqual(packets[10236], snapshot(1, 270, 1))
                    db.execute("""CREATE TRIGGER skip_debit BEFORE UPDATE ON global_manual_points
                                  BEGIN SELECT RAISE(IGNORE); END""")
                    before = tuple(db.iterdump())
                    client.send(12836, upgrade)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(db.iterdump()), before)
                    db.execute("DROP TRIGGER skip_debit")
                    for level, remaining in [(2, 240), (3, 180), (4, 90), (5, 0)]:
                        client.send(12836, upgrade)
                        self.assertEqual(dict(self.replies(client))[10236], snapshot(level, remaining))
                    client.send(12836, upgrade)
                    self.assertEqual(self.replies(client), [])
                    client.send(10562, example_body(10562, "sort_manual_pages"))
                    self.assertNotIn(10236, dict(self.replies(client)))
                    self.assertEqual(load_bag(db, role), overflow)
                    break
                self.assertTrue(game.grant_item("local", role, PAGE, 302))
                stack = next(iter(load_bag(db, role).values()))
                client.send(10562, example_body(10562, "sort_manual_pages"))
                self.assertNotIn(10236, dict(self.replies(client)))
                with db:
                    db.execute("UPDATE global_role_stats SET level=99")
                client.send(10894, integer(1, 0) + integer(2, stack.guid) + integer(3, 1))
                self.assertEqual(dict(self.replies(client))[10236], snapshot(0, 1))
                client.send(12836, learn)
                self.assertEqual(self.replies(client), [])
                client.send(10894, integer(1, 0) + integer(2, stack.guid) + integer(3, 5))
                self.assertEqual(dict(self.replies(client))[10236], snapshot(0, 6))
                before = tuple(db.iterdump())
                client.send(10894, integer(1, 0) + integer(2, stack.guid) + integer(3, 295))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(db.iterdump()), before)
                db.execute("""CREATE TRIGGER reject_points BEFORE UPDATE ON global_manual_points
                              BEGIN SELECT RAISE(IGNORE); END""")
                before = tuple(db.iterdump())
                client.send(10562, example_body(10562, "sort_manual_pages"))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(db.iterdump()), before)
                db.execute("DROP TRIGGER reject_points")
                client.send(10562, example_body(10562, "sort_manual_pages"))
                self.assertEqual(dict(self.replies(client))[10236], snapshot(0, 300))
                overflow = load_bag(db, role)
                self.assertEqual([s.quantity for s in overflow.values()], [2])
                client.send(12836, learn)
                self.assertEqual(dict(self.replies(client))[10236], snapshot(1, 270))
                client.send(12836, learn)
                self.assertEqual(self.replies(client), [])

    def test_only_completed_manual_recycles_pages_and_full_bag_preserves_input(self):
        profile = PROFILE | {"manual_id": 3, "page_item_id": 9571, "page_salvage": {"item_id": 9523, "quantity": 2}}
        bag = {
            "slots": 2,
            "items": {
                "9531": {"max_stack": 10, "bound": True},
                "9571": {"max_stack": 999, "bound": True},
                "9523": {"max_stack": 3, "bound": True},
            },
        }
        factory = partial(GlobalGameServer, meridians=profile)
        with (
            self.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as db,
        ):
            self.take(client, 10003)
            role = self.create(client, "GhastsBook")
            self.read_scene(client, role, config=meridians.MERIDIAN_CONFIG)
            client.send(10276, integer(1, 1))
            self.replies(client)
            self.assertTrue(game.grant_item("local", role, 9571, 302))
            self.assertTrue(game.grant_item("local", role, 9531, 1))
            with db:
                db.execute("UPDATE global_role_stats SET level=99")
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.assertIn(10236, dict(self.replies(client)))
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.assertNotIn(10236, dict(self.replies(client)))
            self.assertEqual({s.item_id: s.quantity for s in load_bag(db, role).values()}, {9571: 2, 9531: 1})
            for op in [1, 2, 2, 2, 2]:
                client.send(12836, integer(1, op) + integer(2, 3))
                self.assertIn(10236, dict(self.replies(client)))
            before = tuple(db.iterdump())
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.assertEqual(self.replies(client), [])
            self.assertEqual(tuple(db.iterdump()), before)
            with db:
                db.execute("DELETE FROM global_bag WHERE character_id=? AND item_id=9531", (role,))
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.replies(client)
            rewards = load_bag(db, role)
            self.assertEqual(sorted((s.item_id, s.quantity) for s in rewards.values()), [(9523, 1), (9523, 3)])
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.replies(client)
            self.assertEqual(load_bag(db, role), rewards)

    def test_sort_only_recycles_surplus_bound_rank_one_books_for_learned_manual(self):
        profile = PROFILE | {"rank_one_salvage": {"book_id": 9552, "reserve": 3, "reward_id": 9523}}
        bag = {
            "slots": 10,
            "items": BAG["items"]
            | {
                "9552": {"max_stack": 1, "bound": True},
                "9572": {"max_stack": 1, "bound": True},
                "9523": {"max_stack": 99, "bound": True},
            },
        }
        factory = partial(GlobalGameServer, meridians=profile)
        with (
            self.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as db,
        ):
            self.take(client, 10003)
            role = self.create(client, "RankOne")
            self.read_scene(client, role, config=meridians.MERIDIAN_CONFIG)
            client.send(10276, integer(1, 1))
            self.replies(client)
            for item, amount in [(9552, 6), (9572, 1), (9551, 30)]:
                self.assertTrue(game.grant_item("local", role, item, amount))

            def sort_books():
                client.send(10562, example_body(10562, "sort_rank_one_books"))
                return dict(self.replies(client))

            def books():
                return sorted((s.item_id, s.quantity) for s in load_bag(db, role).values())

            with db:
                db.execute("UPDATE global_bag SET bound=0 WHERE character_id=? AND slot=0", (role,))
            initial = books()
            sort_books()
            self.assertEqual(books(), initial)
            with db:
                db.execute("UPDATE global_role_stats SET level=99")
            sort_books()
            self.assertEqual(books(), initial)
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.assertIn(10236, dict(self.replies(client)))
            client.send(12836, integer(1, 1) + integer(2, 1))
            self.assertIn(10236, dict(self.replies(client)))
            client.send(10562, example_body(10562, "sort_manual_pages"))
            self.replies(client)
            self.assertEqual(books(), [(9552, 1)] * 6 + [(9572, 1)])
            db.execute("""CREATE TRIGGER reject_reward BEFORE INSERT ON global_bag
                          WHEN NEW.item_id=9523 BEGIN SELECT RAISE(ABORT, 'reward rejected'); END""")
            before = tuple(db.iterdump())
            self.assertEqual(sort_books(), {})
            self.assertEqual(tuple(db.iterdump()), before)
            db.execute("DROP TRIGGER reject_reward")
            sort_books()
            expected = [(9523, 2)] + [(9552, 1)] * 4 + [(9572, 1)]
            self.assertEqual(books(), expected)
            self.assertEqual([s.item_id for s in load_bag(db, role).values() if not s.bound], [9552])
            sort_books()
            self.assertEqual(books(), expected)

    def test_reject_inconsistent_rank_one_salvage(self):
        bag = parse_bag(
            BAG
            | {
                "items": BAG["items"]
                | {"9552": {"max_stack": 1, "bound": True}, "9523": {"max_stack": 99, "bound": True}}
            }
        )
        rule = {"book_id": 9552, "reserve": 3, "reward_id": 9523}
        for change in (
            {"reserve": 0},
            {"reserve": True},
            {"reward_id": 9552},
            {"book_id": 9551},
            {"reward_id": 9551},
            {"book_id": 777},
            {"reward_id": 888},
            {"book_id": 9523},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_profile(PROFILE | {"rank_one_salvage": rule | change}, bag)
