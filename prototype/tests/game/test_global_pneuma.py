"""Exercise Snowfox ownership through the mission reward and backpack."""

import sqlite3
import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
from protocol.examples import example_body

from pwm.game import global_pneuma
from pwm.game.global_game import Scene
from pwm.game.global_inventory import USE_ITEM
from pwm.game.global_item_data import backpack_from_tables
from pwm.protocol.global_wire import integer, scalar_fields

QUEST = dict(
    fixture.LAB_QUEST,
    mission_id=1938,
    unlock_function=108,
    unlock_function_min_level=40,
    experience=0,
    items=[{"item_id": 13000, "quantity": 1}],
    action={"complete_on_accept": True},
)
BAG = {"slots": 2, "items": {"13000": {"max_stack": 999, "bound": True}}}


class SnowfoxTest(unittest.TestCase):
    """Check level and mission gates, single consumption and durable shard counts."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def low_grade_bag(self):
        """Prepare two ordinary cards, a higher grade and a shard without a specific card."""
        keys = (13000, 13012, 13020, 13032, 13060, 13066, 13072, 14954, 14955)
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\tColor\n"
            + "".join(
                f"{key}\t999\t1\t40\t999\t-1\t0\t-1\t-1\t{int(key != 13000)}\t{4 if key >= 13060 else 2}\n"
                for key in keys
            )
        )
        uses = (
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\tNeatenAutoUseType\tUseParamC\n"
            "13000\t291\t0\t1\t1\t1\t-1\t-1\t0\n"
            "13012\t292\t0\t1\t1\t1\t-1\t6\t0\n"
            "13020\t291\t0\t1\t2\t1\t-1\t-1\t0\n"
            "13032\t292\t0\t1\t2\t1\t-1\t6\t0\n"
            "14954\t292\t0\t1\t-1\t3\t-1\t6\t0\n"
            "14955\t292\t0\t1\t-1\t2\t-1\t6\t0\n"
            "13060\t291\t0\t1\t4\t1\t-1\t-1\t0\n"
            "13066\t291\t0\t1\t4\t1\t-1\t-1\t1\n"
            "13072\t292\t0\t1\t4\t1\t-1\t14\t0\n"
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        items = {str(k): {"bound": True} for k in keys}
        return backpack_from_tables(self.directory, {"slots": 6, "items": items})

    def updates(self, client):
        client.send(1)
        replies = []
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet[0] == 11109:
                replies.append(packet[1])
        return replies

    def test_firephoenix_shards_require_the_ordinary_card_and_selected_grade(self):
        """Keep SP scrolls and unowned shards intact when sorting ordinary A cards."""
        bag = self.low_grade_bag()
        with (
            self.serve(Scene(41, (0, 0, 0)), bag=bag, quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS) as (
                web,
                game,
            ),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "PhoenixSort")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.updates(client)
            with db:
                db.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            for key, count in ((13072, 3), (13066, 1), (13060, 1)):
                self.assertTrue(game.grant_item("local", role, key, count))
            for item in (13066, 13060):
                guid = db.execute("SELECT guid FROM global_bag WHERE item_id=?", (item,)).fetchone()[0]
                client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
                self.assertEqual(len(self.updates(client)), int(item == 13060))
                if item == 13066:
                    client.send(10562, example_body(10562, "sort_a_shards"))
                    self.assertEqual(self.updates(client), [])
            client.send(10562, example_body(10562, "sort_low_grade_shards"))
            self.assertEqual(self.updates(client), [])
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.assertEqual(len(self.updates(client)), 1)
            self.assertEqual(dict(db.execute("SELECT card_id, shards FROM global_pneuma")), {4: 3})
            self.assertEqual(dict(db.execute("SELECT item_id, quantity FROM global_bag")), {13000: 1, 13066: 1})
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.assertEqual(self.updates(client), [])

    def test_universal_shards_are_stored_by_grade_without_assigning_a_card(self):
        """Keep separate A and S balances on manual use, sort and reconnect."""
        serve = partial(
            self.serve,
            Scene(41, (0, 0, 0)),
            bag=self.low_grade_bag(),
            quest=QUEST,
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        with (
            serve() as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "Universal")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.updates(client)
            with db:
                db.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            for key, quantity in ((14954, 3), (14955, 5)):
                self.assertTrue(game.grant_item("local", role, key, quantity))
            guid = db.execute("SELECT guid FROM global_bag WHERE item_id=14954").fetchone()[0]
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
            self.assertEqual(self.updates(client), [example_body(11109, "universal_s")])
            db.execute("""CREATE TRIGGER skip_grade BEFORE INSERT ON global_pneuma_universal
                          WHEN NEW.grade=2 BEGIN SELECT RAISE(IGNORE); END""")
            client.send(10562, example_body(10562, "sort_low_grade_shards"))
            self.assertEqual(self.updates(client), [])
            self.assertEqual(dict(db.execute("SELECT grade, shards FROM global_pneuma_universal")), {3: 1})
            self.assertEqual(
                dict(db.execute("SELECT item_id, quantity FROM global_bag")), {13000: 1, 14954: 2, 14955: 5}
            )
            db.execute("DROP TRIGGER skip_grade")
            client.send(10562, example_body(10562, "sort_low_grade_shards"))
            self.assertEqual(self.updates(client), [example_body(11109, "both_grades")])
            client.send(10562, example_body(10562, "sort_low_grade_shards"))
            self.assertEqual(self.updates(client), [])
            self.assertEqual(dict(db.execute("SELECT item_id, quantity FROM global_bag")), {13000: 1})
            self.assertIsNone(db.execute("SELECT 1 FROM global_pneuma").fetchone())
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.assertEqual(self.updates(client), [example_body(11109, "grades_restored")])

    def test_sort_updates_only_owned_low_grade_cards_and_restores_both(self):
        """Apply selected shards once, retaining the bag on a failed card write."""
        bag = self.low_grade_bag()
        serve = partial(
            self.serve, Scene(41, (0, 0, 0)), bag=bag, quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS
        )
        request = example_body(10562, "sort_low_grade_shards")

        with serve() as (web, game), closing(web.connect()) as db:
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "WinterFox")
                self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
                client.send(10276, integer(1, 1))
                self.updates(client)
                with db:
                    db.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
                for commit in (False, True):
                    self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
                for key, count in ((13012, 4), (13072, 2)):
                    self.assertTrue(game.grant_item("local", role, key, count))
                client.send(10562, request)
                self.assertEqual(self.updates(client), [])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 3)
                scroll = db.execute("SELECT guid FROM global_bag WHERE item_id=13000").fetchone()[0]
                client.send(USE_ITEM, integer(1, 0) + integer(2, scroll) + integer(3, 1))
                self.assertEqual(self.updates(client), [example_body(11109, "activated")])
                db.execute("""CREATE TRIGGER skip_shards BEFORE UPDATE ON global_pneuma
                              BEGIN SELECT RAISE(IGNORE); END""")
                client.send(10562, request)
                self.assertEqual(self.updates(client), [])
                self.assertEqual(db.execute("SELECT quantity FROM global_bag WHERE item_id=13012").fetchone()[0], 4)
                db.execute("DROP TRIGGER skip_shards")
                shard = db.execute("SELECT guid FROM global_bag WHERE item_id=13012").fetchone()[0]
                client.send(USE_ITEM, integer(1, 0) + integer(2, shard) + integer(3, 1))
                self.assertEqual(self.updates(client), [example_body(11109, "one_shard")])
                client.send(10562, request)
                self.assertEqual(self.updates(client), [example_body(11109, "four_shards")])
                client.send(10562, request)
                self.assertEqual(self.updates(client), [])
                self.assertEqual(
                    [tuple(r) for r in db.execute("SELECT item_id, quantity FROM global_bag")], [(13072, 2)]
                )
                for key, quantity in ((13012, 3), (13020, 2)):
                    self.assertTrue(game.grant_item("local", role, key, quantity))
                scroll = db.execute("SELECT guid FROM global_bag WHERE item_id=13020").fetchone()[0]
                for count, expected in ((2, None), (1, 0), (1, 50)):
                    client.send(USE_ITEM, integer(1, 0) + integer(2, scroll) + integer(3, count))
                    packets = self.updates(client)
                    if expected is None:
                        self.assertFalse(packets)
                    else:
                        self.assertEqual(len(packets), 1)
                        card = dict(scalar_fields(dict(scalar_fields(packets[0]))[1]))
                        self.assertEqual((card[1], card[4]), (2, expected))
                self.assertTrue(game.grant_item("local", role, 13032, 6))
                db.execute("""CREATE TRIGGER reject_second_card BEFORE UPDATE ON global_pneuma
                              WHEN NEW.card_id=2 BEGIN SELECT RAISE(ABORT, 'card unavailable'); END""")
                client.send(10562, request)
                self.assertEqual(self.updates(client), [])
                self.assertEqual(dict(db.execute("SELECT card_id, shards FROM global_pneuma")), {1: 4, 2: 50})
                db.execute("DROP TRIGGER reject_second_card")
                client.send(10562, request)
                changed = [dict(scalar_fields(dict(scalar_fields(body))[1])) for body in self.updates(client)]
                self.assertCountEqual([(card[1], card[4]) for card in changed], [(1, 7), (2, 56)])
                self.assertEqual(dict(db.execute("SELECT item_id, quantity FROM global_bag")), {13072: 2})
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            (snapshot,) = self.updates(client)
            self.assertEqual(snapshot, example_body(11109, "two_cards_restored"))
            cards = [dict(scalar_fields(body)) for tag, body in scalar_fields(snapshot) if tag == 1]
            self.assertEqual([(card[1], card[4]) for card in cards], [(1, 7), (2, 56)])

    def test_legacy_collection_keeps_shards_on_schema_upgrade(self):
        """Apply the one-star default once without resetting later progress."""
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE global_pneuma (character_id INTEGER, card_id INTEGER, shards INTEGER)")
            db.execute("INSERT INTO global_pneuma VALUES (7, 4, 150)")
            global_pneuma.create_schema(db)
            self.assertEqual(db.execute("SELECT stars, shards FROM global_pneuma").fetchone(), (1, 150))
            db.execute("UPDATE global_pneuma SET stars=2, shards=130")
            global_pneuma.create_schema(db)
            self.assertEqual(db.execute("SELECT stars, shards FROM global_pneuma").fetchone(), (2, 130))

    def test_firephoenix_uses_ordinary_shards_through_six_stars(self):
        """Spend each next rank's cost once and preserve unused universal shards."""
        with (
            self.serve(
                Scene(41, (0, 0, 0)), bag=self.low_grade_bag(), quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS
            ) as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "PhoenixStar")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.updates(client)
            with db:
                db.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            for item, amount in ((13060, 1), (13072, 150), (14955, 2)):
                self.assertTrue(game.grant_item("local", role, item, amount))
            guid = db.execute("SELECT guid FROM global_bag WHERE item_id=13060").fetchone()[0]
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
            self.assertEqual(len(self.updates(client)), 1)
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.assertEqual(len(self.updates(client)), 1)
            client.send(10562, example_body(10562, "sort_low_grade_shards"))
            self.assertEqual(len(self.updates(client)), 1)
            request = integer(1, 3) + integer(2, 4) + integer(3, 0) + integer(4, -1) + integer(5, 0)
            for stars, remaining in enumerate((130, 105, 75, 40, 0), 2):
                client.send(12445, request)
                (packet,) = self.updates(client)
                fields = dict(scalar_fields(packet))
                card = dict(scalar_fields(fields[1]))
                self.assertEqual((fields[3], card[1], card[2], card[4]), (2, 4, stars, remaining))
            client.send(12445, request)
            self.assertEqual(self.updates(client), [])
            self.assertEqual(dict(db.execute("SELECT grade, shards FROM global_pneuma_universal")), {2: 2})

            self.assertTrue(game.grant_item("local", role, 13072, 3))
            db.execute("""CREATE TRIGGER skip_dust BEFORE INSERT ON global_wallet
                          WHEN NEW.currency_type=9 BEGIN SELECT RAISE(IGNORE); END""")
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.assertEqual(self.updates(client), [])
            self.assertEqual(db.execute("SELECT quantity FROM global_bag WHERE item_id=13072").fetchone()[0], 3)
            db.execute("DROP TRIGGER skip_dust")
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.take(client, 10408)
            self.assertEqual(self.take_body(client, 12432), example_body(12432, "sorted_souldust"))
            client.send(10562, example_body(10562, "sort_a_shards"))
            self.assertEqual(self.updates(client), [])
            self.assertEqual(dict(db.execute("SELECT currency_type, balance FROM global_wallet")), {9: 12})
            self.assertEqual(tuple(db.execute("SELECT stars, shards FROM global_pneuma").fetchone()), (6, 0))
            self.assertIsNone(db.execute("SELECT 1 FROM global_bag WHERE item_id=13072").fetchone())

        with (
            self.serve(
                Scene(41, (0, 0, 0)), bag=self.low_grade_bag(), quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS
            ) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            self.take(client, 10408)
            self.assertEqual(self.take_body(client, 12432), example_body(12432, "sorted_souldust"))

            self.updates(client)
            self.assertTrue(game.grant_item("local", role, 13072, 2))
            guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 2))
            self.take(client, 10408)
            self.assertEqual(self.updates(client), [])
            with closing(web.connect()) as db:
                self.assertEqual(dict(db.execute("SELECT currency_type, balance FROM global_wallet")), {9: 20})
                self.assertEqual(tuple(db.execute("SELECT stars, shards FROM global_pneuma").fetchone()), (6, 0))

    def test_star_up_spends_only_owned_shards_and_restores_the_capped_card(self):
        """Keep the saved star and shard count together on rejection, failure and reentry."""
        serve = partial(
            self.serve, Scene(41, (0, 0, 0)), bag=BAG, quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS
        )
        request = example_body(12445, "snowfox_star_up")
        with (
            serve() as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "WinterStars")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.updates(client)
            with db:
                db.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            guid = db.execute("SELECT guid FROM global_bag WHERE item_id=13000").fetchone()[0]
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
            self.assertEqual(self.updates(client), [example_body(11109, "activated")])
            client.send(12445, request)
            self.assertEqual(self.updates(client), [])
            self.assertTrue(game.grant_item("local", role, 13000, 1))
            guid = db.execute("SELECT guid FROM global_bag WHERE item_id=13000").fetchone()[0]
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
            self.assertEqual(self.updates(client), [example_body(11109, "duplicate_scroll")])
            for invalid in (
                b"",
                request[:-1],
                request + integer(2, 1),
                request + integer(6, 3),
                integer(1, 0) + request[2:],
                request[:-1] + bytes([1]),
            ):
                client.send(12445, invalid)
                self.assertEqual(self.updates(client), [])
            db.execute("""CREATE TRIGGER skip_change BEFORE UPDATE ON global_pneuma
                          BEGIN SELECT RAISE(IGNORE); END""")
            client.send(12445, request)
            self.assertEqual(self.updates(client), [])
            db.execute("DROP TRIGGER skip_change")
            client.send(12445, example_body(12445, "snowfox_star_up"))
            self.assertEqual(self.updates(client), [example_body(11109, "snowfox_two_stars")])
            client.send(12445, request)
            self.assertEqual(self.updates(client), [example_body(11109, "snowfox_three_stars")])
            client.send(12445, request)
            self.assertEqual(self.updates(client), [])
            self.assertEqual(tuple(db.execute("SELECT stars, shards FROM global_pneuma").fetchone()), (3, 35))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
            client.send(10276, integer(1, 1))
            self.assertEqual(self.updates(client), [example_body(11109, "snowfox_stars_restored")])

    def test_snowfox_use_and_restore(self):
        def drain(client):
            client.send(1)
            updates = []
            while (packet := client.receive()) != (2, b""):
                self.assertIsNotNone(packet)
                if packet[0] == 11109:
                    data = dict(scalar_fields(packet[1]))
                    card = dict(scalar_fields(data[1]))
                    case = {3: "activated", 4: "duplicate_scroll", 0: "restored"}[data[3]]
                    self.assertEqual(packet[1], example_body(11109, case))
                    updates.append((data[3], card[1], card[2], card[4], card[7]))
            return updates

        serve = partial(
            self.serve, Scene(41, (0, 0, 0)), bag=BAG, quest=QUEST, starting_stats=fixture.LAB_STARTING_STATS
        )
        with serve() as (web, game), closing(web.connect()) as db:
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SnowfoxOwner")
                self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(drain(client), [])
                self.assertTrue(game.grant_item("local", role, 13000, 1))
                guid = db.execute("SELECT guid FROM global_bag WHERE character_id = ?", (role,)).fetchone()[0]

                def use(count=1):
                    client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, count))
                    return drain(client)

                def level(value):
                    with db:
                        db.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (value, role))

                level(40)
                self.assertEqual(use(), [])
                for commit in (False, True):
                    self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
                level(39)
                self.assertEqual(use(), [])
                level(40)
                self.assertEqual(use(2), [])
                self.assertEqual(db.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0], 2)
                db.execute("""
                    CREATE TRIGGER reject_scroll BEFORE UPDATE ON global_bag
                    BEGIN SELECT RAISE(ABORT, 'stack unavailable'); END
                """)
                self.assertEqual(use(), [])
                self.assertIsNone(db.execute("SELECT 1 FROM global_pneuma").fetchone())
                db.execute("DROP TRIGGER reject_scroll")
                self.assertEqual(use(), [(3, 1, 1, 0, 1)])
                self.assertEqual(use(), [(4, 1, 1, 50, 1)])
                self.assertEqual(use(), [])
                self.assertIsNone(db.execute("SELECT 1 FROM global_bag WHERE guid = ?", (guid,)).fetchone())
        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, 40, class_id=41, config={587: 0, 1445: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(drain(client), [(0, 1, 1, 50, 1)])
