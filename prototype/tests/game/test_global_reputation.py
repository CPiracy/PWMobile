"""Exercise Dark Sigil use and role-level daily limits over TCP."""

import sqlite3
import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.examples import example_body

from pwm.game import global_reputation
from pwm.game.global_item_data import backpack_from_tables
from pwm.protocol.global_wire import integer, scalar_fields


class ReputationTest(unittest.TestCase):
    """Treat all three grades as one per-character source of reputation."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def sigils(self):
        items = ((929, 2), (930, 4), (931, 6))
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\n"
            + "".join(f"{key}\t9999\t1\t59\t999\t-1\t0\t-1\t-1\t1\n" for key, _ in items)
        )
        uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\tNeatenAutoUseType\n" + "".join(
            f"{key}\t265\t0\t1\t{amount}\t0\t-1\t12\n" for key, amount in items
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        return backpack_from_tables(self.directory, {"slots": 4, "items": {str(k): {"bound": True} for k, _ in items}})

    def test_counters_are_per_role_and_a_new_day_only_clears_daily_fields(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(global_reputation.SCHEMA)
            before = 4 * 3600 - 1
            limited = global_reputation.sync(db, 1, before, credit=40000)
            self.assertEqual(limited, example_body(11123, "item_limit"))
            self.assertIsNone(global_reputation.sync(db, 1, before, credit=1))
            self.assertIsNone(global_reputation.sync(db, 2, before))
            self.assertEqual(global_reputation.sync(db, 2, before, credit=20), example_body(11123, "three_grades"))
            self.assertEqual(
                dict(scalar_fields(global_reputation.sync(db, 1, before + 1))), {1: 40000, 2: 0, 3: 0, 4: 0}
            )
            db.execute("UPDATE global_reputation SET total=2147483646 WHERE character_id=1")
            self.assertIsNone(global_reputation.sync(db, 1, before + 1, credit=2))
            self.assertEqual(dict(scalar_fields(global_reputation.sync(db, 1, before + 1)))[1], 2147483646)

    def test_auto_use_respects_level_and_rolls_back_all_sigils_on_a_late_write_failure(self):
        with (
            self.serve(bag=self.sigils(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "SigilSort")
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.replies(client)
            for item, count in ((929, 2), (930, 1), (931, 2)):
                self.assertTrue(game.grant_item("local", role, item, count))
                self.take(client, 10408)
            client.send(10562, example_body(10562, "sort_dark_sigils"))
            self.assertEqual(self.replies(client), [])
            with db:
                db.execute("UPDATE global_role_stats SET level=59")
                db.execute("""CREATE TRIGGER reject_third BEFORE DELETE ON global_bag WHEN OLD.item_id=931
                              BEGIN SELECT RAISE(IGNORE); END""")
            client.send(10562, example_body(10562, "sort_dark_sigils"))
            self.assertEqual(self.replies(client), [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 3)
            db.execute("DROP TRIGGER reject_third")
            client.send(10562, example_body(10562, "sort_dark_sigils"))
            for _ in range(3):
                self.take(client, 10408)
            self.assertEqual(self.take_body(client, 11123), example_body(11123, "three_grades"))
            client.send(10562, example_body(10562, "sort_dark_sigils"))
            self.assertEqual(self.replies(client), [])

    def test_manual_use_and_sort_share_cap_across_restart_and_reset_at_four(self):
        serve = partial(self.serve, bag=self.sigils(), starting_stats=fixture.LAB_STARTING_STATS)
        now = 86400 + 4 * 3600 - 1
        with (
            serve() as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: now
            self.take(client, 10003)
            role = self.create(client, "SigilLimit")
            self.read_scene(client, role)
            client.send(10276, integer(1, 1))
            self.replies(client)
            with db:
                db.execute("UPDATE global_role_stats SET level=59")
            self.assertTrue(game.grant_item("local", role, 930, 9999))
            guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
            client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 9999))
            self.take(client, 10408)
            self.assertEqual(self.take(client, 11123), {1: 39996, 2: 39996, 3: 0, 4: 39996})
            self.assertTrue(game.grant_item("local", role, 931, 1))
            guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
            use = integer(1, 0) + integer(2, guid) + integer(3, 1)
            client.send(10894, use)
            self.assertEqual(self.replies(client), [])
            self.assertTrue(game.grant_item("local", role, 929, 2))
            self.take(client, 10408)
            client.send(10562, example_body(10562, "sort_dark_sigils"))
            self.assertEqual(dict(self.replies(client))[11123], example_body(11123, "item_limit"))
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level=59)
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(self.replies(client))[11123], example_body(11123, "item_limit"))
            client.send(10894, use)
            self.assertEqual(self.replies(client), [])
            now += 1
            client.send(10894, use)
            self.take(client, 10408)
            self.assertEqual(self.take_body(client, 11123), example_body(11123, "new_day"))
            client.send(10894, use)
            self.assertEqual(self.replies(client), [])
