"""Exercise talisman activation and surplus shard recycling on the local server."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians as meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_shop import save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import blob, integer

BAG = {
    "slots": 4,
    "items": {
        str(item): {"max_stack": 9999, "bound": item == 38100, "min_level": 199, "max_level": 999}
        for item in (38051, 38173, 38100)
    },
}
DIJIANG = {
    "data_id": 45,
    "server_level": 199,
    "shard": 38051,
    "quantity": 50,
    "silver": 1000000,
    "reward": 38100,
    "yield_per_shard": 1,
}


def snapshot(active, unlocked=True):
    entry = integer(1, 45) + integer(2, int(active)) + integer(3, int(unlocked)) + integer(5, 1)
    return integer(1, 0) + blob(2, entry) + integer(3, 0)


class TalismanTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    replies = meridians.AuthoredMeridianTest.replies

    def world(self, level=199, profile=None):
        gate = {
            "max_auto_level": 1,
            "server_level": level,
            "season_prepare_start_level": 2,
            "unlock_time": 100,
            "required_mission": None,
        }
        factory = partial(GlobalGameServer, talismans={"1": DIJIANG} if profile is None else profile)
        return self.serve(
            bag=BAG,
            progression={"1": {"exp_required": 41, "stat_increases": {"max_hp": 11}}},
            level_gate=gate,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=factory,
        )

    def test_table_shard_preserves_level_gate_without_a_use_script(self):
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\n1\t9999\t1\t199\t999\t-1\t0\t-1\t-1\n"
        )
        uses = (
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\tNeatenAutoUseType\n"
            "1\t-1\t-1\t1\t-1\t-1\t-1\t17\n"
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        bag = backpack_from_tables(self.directory, {"slots": 4, "items": {"1": {"bound": False}}})
        item = bag.items[1]
        self.assertEqual((item.min_level, item.max_level, item.auto_use_category), (199, 999, 17))

    def test_invalid_profiles(self):
        for profile in (
            {"1": DIJIANG, "2": DIJIANG | {"data_id": 36}},
            {"1": DIJIANG | {"reward": 38051}},
            {"1": DIJIANG | {"shard": 42}},
            {"1": DIJIANG | {"quantity": 0}},
            {"1": DIJIANG | {"silver": True}},
        ):
            with self.subTest(profile=profile), self.assertRaises(ValueError), self.world(profile=profile):
                self.fail("Unexpected valid profile")

    def test_activate_once_and_sort_only_surplus_after_restart(self):
        """Consume shards only for a valid activation and recycle the surplus once."""

        def contents():
            """Read the item quantities remaining in the character's bag."""
            return {stack.item_id: stack.quantity for stack in load_bag(db, role).values()}

        for phase in ("locked", "unlocked", "restored"):
            with (
                self.world(198 if phase == "locked" else 199) as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if phase == "locked":
                    role = self.create(client, "Talismans")
                else:
                    client.send(11271, integer(1, role))
                self.replies(client)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(10290, example_body(10290, "roster"))
                self.assertEqual(dict(self.replies(client))[11840], snapshot(phase == "restored", phase != "locked"))
                if phase == "locked":
                    self.assertTrue(game.grant_item("local", role, 38051, 53))
                    self.assertTrue(game.grant_item("local", role, 38173, 5))
                    with db:
                        save_wallet_balance(db, role, 0, 2000000)
                    client.send(12470, example_body(12470, "dijiang"))
                    self.assertNotIn(12230, dict(self.replies(client)))
                    self.assertEqual(wallet_balance(db, role, 0, 0), 2000000)
                    continue
                if phase == "unlocked":
                    client.send(12470, example_body(12470, "dijiang"))
                    self.assertNotIn(12230, dict(self.replies(client)))
                    with db:
                        db.execute("UPDATE global_role_stats SET level=199 WHERE character_id=?", (role,))
                    client.send(10562, example_body(10562, "sort_talisman_surplus"))
                    self.replies(client)
                    self.assertEqual(contents(), {38051: 53, 38173: 5})
                    for bad in (integer(1, 2), integer(1, 1) * 2, integer(1, fixture.WIRE_MINUS_ONE)):
                        client.send(12470, bad)
                        self.assertNotIn(12230, dict(self.replies(client)))
                    self.assertEqual(contents(), {38051: 53, 38173: 5})
                    self.assertEqual(wallet_balance(db, role, 0, 0), 2000000)
                    with db:
                        save_wallet_balance(db, role, 0, 999999)
                    client.send(12470, example_body(12470, "dijiang"))
                    self.assertNotIn(12230, dict(self.replies(client)))
                    self.assertEqual(contents(), {38051: 53, 38173: 5})
                    with db:
                        save_wallet_balance(db, role, 0, 2000000)
                    db.execute("""CREATE TRIGGER stop_activation BEFORE INSERT ON global_talismans
                                  BEGIN SELECT RAISE(IGNORE); END""")
                    client.send(12470, example_body(12470, "dijiang"))
                    self.assertNotIn(12230, dict(self.replies(client)))
                    self.assertEqual(contents(), {38051: 53, 38173: 5})
                    self.assertEqual(wallet_balance(db, role, 0, 0), 2000000)
                    db.execute("DROP TRIGGER stop_activation")
                    client.send(12470, example_body(12470, "dijiang"))
                    packets = dict(self.replies(client))
                    self.assertEqual(packets[12230], integer(1, 1))
                    self.assertEqual(packets[11840], snapshot(True))
                    self.assertEqual(contents(), {38051: 3, 38173: 5})
                    continue
                self.assertTrue(game.grant_item("local", role, 38051, 50))
                client.send(12470, example_body(12470, "dijiang"))
                self.assertNotIn(12230, dict(self.replies(client)))
                self.assertEqual(wallet_balance(db, role, 0, 0), 1000000)
                client.send(10562, example_body(10562, "sort_with_one_auto_use_category_synthetic"))
                self.replies(client)
                self.assertEqual(contents(), {38051: 53, 38173: 5})
                db.execute("""CREATE TRIGGER stop_reward BEFORE INSERT ON global_bag WHEN NEW.item_id=38100
                              BEGIN SELECT RAISE(ABORT, 'reward refused'); END""")
                client.send(10562, example_body(10562, "sort_talisman_surplus"))
                self.replies(client)
                self.assertEqual(contents(), {38051: 53, 38173: 5})
                db.execute("DROP TRIGGER stop_reward")
                for _ in range(2):
                    client.send(10562, example_body(10562, "sort_talisman_surplus"))
                    self.replies(client)
                    self.assertEqual(contents(), {38100: 53, 38173: 5})
