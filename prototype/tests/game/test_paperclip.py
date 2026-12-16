"""Verify optional Paperclip book rewards without treating text IDs as amounts."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians as meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_inventory import load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_shop import MAX_BALANCE, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields


class PaperclipTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    replies = meridians.AuthoredMeridianTest.replies

    def profile(self, **options):
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\n"
        )
        uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\tNeatenAutoUseType\n"
        items = {}
        for item, text in zip(range(70211, 70220), range(22041, 22050), strict=True):
            items[str(item)] = {"bound": True}
            common += f"{item}\t999\t1\t1\t999\t-1\t0\t-1\t-1\t1\n"
            uses += f"{item}\t267\t0\t1\t{text}\t91018\t-1\t5\n"
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        return backpack_from_tables(self.directory, {"slots": 12, "items": items, **options})

    def test_require_explicit_valid_payout(self):
        for value in (0, -1, True, 2**31, "10", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.profile(paperclip_book_silver=value)
        self.assertTrue(all(item.wallet_credit is None for item in self.profile().items.values()))

    def test_skip_mismatched_page_or_reward_reference(self):
        self.profile()
        path = self.directory / "UsableItem_JD.txt"
        rows = path.read_text(encoding="utf-8-sig").replace("22041", "22042").replace("91018", "91019", 2)
        path.write_text(rows.replace("22043", "22044"), encoding="utf-8-sig")
        items = {str(item): {"bound": True} for item in range(70211, 70215)}
        bag = backpack_from_tables(self.directory, {"slots": 4, "items": items, "paperclip_book_silver": 7})
        self.assertEqual(
            {key: item.wallet_credit for key, item in bag.items.items() if item.wallet_credit}, {70214: (0, 7)}
        )

    def test_manual_use_then_sort_then_relogin(self):
        serve = partial(
            self.serve, bag=self.profile(paperclip_book_silver=7), starting_stats=fixture.LAB_STARTING_STATS
        )
        role = None
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if restored:
                    client.send(11271, integer(1, role))
                else:
                    role = self.create(client, "Reader")
                self.replies(client)
                client.send(10276, integer(1, 1))
                self.replies(client)
                if restored:
                    self.assertFalse(load_bag(db, role))
                    self.assertEqual(wallet_balance(db, role, 0, 0), 126)
                    client.send(10562, example_body(10562, "sort_paperclip_books"))
                    self.assertNotIn(12432, dict(self.replies(client)))
                    continue
                for item in range(70211, 70220):
                    self.assertTrue(game.grant_item("local", role, item, 2))
                self.replies(client)
                books = load_bag(db, role)
                client.send(10562, example_body(10562, "sort_with_one_auto_use_category_synthetic"))
                self.replies(client)
                self.assertEqual(load_bag(db, role), books)
                guid = next(iter(books.values())).guid
                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12432]))[10], 7)
                remaining = load_bag(db, role)
                with db:
                    save_wallet_balance(db, role, 0, MAX_BALANCE - 7)
                client.send(10562, example_body(10562, "sort_paperclip_books"))
                self.assertNotIn(12432, dict(self.replies(client)))
                self.assertEqual(load_bag(db, role), remaining)
                self.assertEqual(wallet_balance(db, role, 0, 0), MAX_BALANCE - 7)
                with db:
                    save_wallet_balance(db, role, 0, 7)
                client.send(10562, example_body(10562, "sort_paperclip_books"))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12432]))[10], 126)
                self.assertFalse(load_bag(db, role))
