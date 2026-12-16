"""Exercise storage of Path of Enlightenment materials through Sort."""

import unittest
from contextlib import closing

import test_authored_meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_inventory import add_items, load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.protocol.global_wire import integer, scalar_fields


class StudyBagTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_category_alone_does_not_authorize_an_unrelated_script(self):
        """Refuse the same item if its script no longer identifies a study material."""
        tables = {
            "CommonItem": "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
            "IsSeasonLimit\tProfessionRequire\tSexReq\n9500\t999\t1\t99\t999\t-1\t0\t-1\t-1\n",
            "UsableItem": "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\t"
            "NeatenAutoUseType\n9500\t999\t0\t1\t-1\t-1\t-1\t9\n",
        }
        for table, content in tables.items():
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        bag = backpack_from_tables(self.directory, {"slots": 2, "items": {"9500": {"bound": True}}})
        self.assertIsNone(bag.items[9500].auto_use_category)

    def test_sort_study_materials_respects_level_capacity_and_atomicity(self):
        """Keep unknown templates and overflow in the bag and restore paired counts on login."""
        ids = (9500, 9513, 9533)
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\n"
            + "".join(f"{key}\t999\t1\t{121 if key == 9533 else 99}\t999\t-1\t0\t-1\t-1\t1\n" for key in ids)
        )
        uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\tNeatenAutoUseType\n" + "".join(
            f"{key}\t-1\t-1\t1\t-1\t-1\t-1\t9\n" for key in ids
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        bag = backpack_from_tables(self.directory, {"slots": 5, "items": {str(k): {"bound": True} for k in ids}})
        sort = example_body(10562, "sort_study_materials")
        role = None
        remaining = None
        for restored in (False, True):
            with (
                self.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if restored:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                else:
                    role = self.create(client, "StudyBag")
                self.read_scene(client, role, level=121 if restored else 1)
                client.send(10276, integer(1, 1))
                packets = dict(self.replies(client))
                if restored:
                    self.assertEqual(packets[12092], example_body(12092, "two_materials"))
                    self.assertEqual(load_bag(db, role), remaining)
                    break
                self.assertNotIn(12092, packets)
                with db:
                    for key in ids:
                        add_items(db, role, bag, key, 3)
                    db.execute("UPDATE global_role_stats SET level=98")
                client.send(10562, sort)
                self.assertNotIn(12092, dict(self.replies(client)))
                self.assertEqual(len(load_bag(db, role)), 3)
                db.execute("UPDATE global_role_stats SET level=99")
                client.send(10562, example_body(10562, "sort_study_materials"))
                self.assertEqual(list(scalar_fields(dict(self.replies(client))[12092])), [(1, 9500), (2, 3)])
                with db:
                    db.execute("UPDATE global_role_stats SET level=121")
                    db.execute("UPDATE global_study_materials SET quantity=99998")
                    add_items(db, role, bag, 9500, 2)
                    db.execute("""
                        CREATE TRIGGER skip_study BEFORE INSERT ON global_study_materials
                        WHEN NEW.item_id=9533 BEGIN SELECT RAISE(IGNORE); END
                    """)
                before = tuple(db.iterdump())
                client.send(10562, sort)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(db.iterdump()), before)
                db.execute("DROP TRIGGER skip_study")
                client.send(10562, sort)
                self.assertEqual(dict(self.replies(client))[12092], example_body(12092, "two_materials"))
                remaining = load_bag(db, role)
                self.assertEqual({s.item_id: s.quantity for s in remaining.values()}, {9513: 3, 9500: 1})
                client.send(10562, sort)
                self.assertNotIn(12092, dict(self.replies(client)))
                self.assertEqual(load_bag(db, role), remaining)
