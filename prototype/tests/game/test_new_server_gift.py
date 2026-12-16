"""Exercise sequential gift claims independently of Daily Sign-In."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

REQUEST = integer(1, 1)
RESET = 20 * 86400 + 4 * 3600
BAG = {
    "slots": 2,
    "items": {
        "20105": {
            "max_stack": 1,
            "bound": True,
            "mount_skin": {"fashion_id": 81, "color_id": 12, "duration_seconds": 604800, "mount_id": 1},
        },
        "2000": {"max_stack": 99, "bound": True},
    },
}
GIFTS = {
    "rewards": [
        {"items": [{"item_id": 20105, "quantity": 1}, {"item_id": 2000, "quantity": 5}], "silver": 100000},
        {"silver": 9},
    ]
}


class NewServerGiftTest(unittest.TestCase):
    """Use one real first-day bundle and a small authored follow-up reward."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    replies = practice.GlobalPracticeTest.replies

    def world(self, *, bag=BAG, gifts=GIFTS):
        factory = partial(GlobalGameServer, new_server_gift=gifts)
        return self.serve(
            Scene(11, fixture.SPAWN, mount_min_level=1),
            game_factory=factory,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        )

    def enter(self, client, *, returning=False, name="GiftOwner"):
        self.take(client, 10003)
        if returning:
            client.send(11271, integer(1, 1))
            self.take(client, 12354)
        else:
            self.create(client, name)
        login = dict(self.replies(client))
        self.assertIn(10954, login)
        config = dict(scalar_fields(login[12035]))
        self.assertEqual(config.get(1696), 1)
        self.assertNotIn(1697, config)
        self.assertNotIn(49, config)
        client.send(10276, integer(1, 1))
        return dict(self.replies(client))[12128]

    def test_claim_use_and_reset_after_restart(self):
        """Keep the seven-day timer anchored at use and advance at most once per reset."""
        now = RESET - 100
        with self.world() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.assertEqual(dict(scalar_fields(self.enter(client)))[3], 1)
            client.send(10948, REQUEST)
            table = list(scalar_fields(dict(self.replies(client))[10636]))
            first, second = [list(scalar_fields(body)) for tag, body in table if tag == 11]
            self.assertEqual([v for k, v in first if k == 1], [20105, 2000, 0])
            self.assertEqual([v for k, v in first if k == 2], [1, 5, 100000])
            self.assertEqual([v for k, v in second if k == 2], [9])
            for bad in (b"", integer(1, 2), REQUEST + integer(2, 1)):
                client.send(10031, bad)
                self.assertNotIn(10408, dict(self.replies(client)))
            client.send(10031, REQUEST)
            packets = self.replies(client)
            stacks = [dict(scalar_fields(dict(scalar_fields(body))[3])) for msg, body in packets if msg == 10408]
            self.assertEqual([(s[1], s[4]) for s in stacks], [(20105, 1), (2000, 5)])
            self.assertEqual(dict(scalar_fields(dict(packets)[12128]))[3], 0)
            now += 80
            client.send(10894, integer(1, 0) + integer(2, stacks[0][2]) + integer(3, 1))
            use = dict(self.replies(client))
            self.assertIn(13062, use)
            self.assertNotIn(12299, use)
            client.send(12139, integer(1, 1))
            self.assertIn(12373, dict(self.replies(client)))
            client.send(12826, integer(1, 1))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12299]))[2], 1)
            with closing(web.connect()) as db:
                row = db.execute("SELECT fashion_id, expires_at FROM global_mount_skins").fetchone()
                self.assertEqual(tuple(row), (81, now + 604800))
        with self.world() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.assertEqual(dict(scalar_fields(self.enter(client, returning=True)))[3], 0)
            client.send(10031, REQUEST)
            self.replies(client)
            with closing(web.connect()) as db:
                self.assertEqual(wallet_balance(db, 1, SILVER_COIN, 0), 100000)
            now = RESET
            client.send(11829, REQUEST)
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12128]))[3], 1)
            for _ in range(2):
                client.send(10031, REQUEST)
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12128]))[3], 0)
                now += 86400
            with closing(web.connect()) as db:
                self.assertEqual(wallet_balance(db, 1, SILVER_COIN, 0), 100009)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 1)

    def test_reject_partial_bundle(self):
        """The voucher must not be left behind if the stone stack cannot fit."""
        with (
            self.world(bag=BAG | {"slots": 1}) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: RESET
            self.enter(client)
            client.send(10031, REQUEST)
            packets = dict(self.replies(client))
            self.assertNotIn(10408, packets)
            self.assertEqual(dict(scalar_fields(packets[12128]))[3], 1)
            with closing(web.connect()) as db:
                self.assertEqual(wallet_balance(db, 1, SILVER_COIN, 0), 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)

    def test_receipt_failure_is_retryable_and_roles_progress_independently(self):
        """Neither an interrupted transaction nor a missed login consumes a bundle."""
        now = RESET - 3 * 3600 - 1
        gifts = GIFTS | {"utc_offset_minutes": 180}
        with (
            self.world(gifts=gifts) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as a,
            self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as b,
            closing(web.connect()) as db,
        ):
            web.clock = lambda: now
            self.enter(a)
            self.enter(b, name="SecondOwner")
            db.execute("""CREATE TRIGGER reject_receipt BEFORE INSERT ON global_new_server_gifts
                          BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            a.send(10031, REQUEST)
            self.assertNotIn(10408, dict(self.replies(a)))
            self.assertEqual(wallet_balance(db, 1, SILVER_COIN, 0), 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)
            db.execute("DROP TRIGGER reject_receipt")
            a.send(10031, REQUEST)
            self.assertEqual(sum(m == 10408 for m, _ in self.replies(a)), 2)
            now += 1
            a.send(10031, REQUEST)
            self.replies(a)
            self.assertEqual(wallet_balance(db, 1, SILVER_COIN, 0), 100009)
            now += 3 * 86400
            b.send(10031, REQUEST)
            self.assertEqual(sum(m == 10408 for m, _ in self.replies(b)), 2)
            b.send(10031, REQUEST)
            self.replies(b)
            self.assertEqual(wallet_balance(db, 2, SILVER_COIN, 0), 100000)

    def test_invalid_profiles_are_rejected_before_use(self):
        """Reject unknown items, duplicate lines and invalid time offsets."""
        item = {"item_id": 2000, "quantity": 1}
        for profile in (
            {"rewards": []},
            {"rewards": [{}]},
            {"rewards": [{"silver": True}]},
            {"rewards": [{"items": [item, item]}]},
            {"rewards": [{"items": [item | {"item_id": 999}]}]},
            GIFTS | {"utc_offset_minutes": 841},
        ):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                with self.world(gifts=profile):
                    self.fail("Invalid new server gift profile accepted")
