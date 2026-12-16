"""Exercise the quest-earned Mount Spirit through the Fairy collection."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields

QUEST = {
    "mission_id": 522,
    "scene_class": 11,
    "npc": {"data_id": 2647, "position": list(fixture.SPAWN), "radius": 2},
    "action": {"complete_on_accept": True},
}
MISSION = integer(1, 522)
NONE = 2**64 - 1


class MountSpiritTest(unittest.TestCase):
    """Keep the Fairy roster independent of pets and Phantom Beasts."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    replies = practice.GlobalPracticeTest.replies

    def world(self, mission=522):
        """Start the same local quest profile against the test database."""
        factory = partial(GlobalGameServer, mount_spirit_mission=mission)
        return self.serve(quest=QUEST, game_factory=factory, starting_stats=fixture.LAB_STARTING_STATS)

    def test_bash_requires_earned_mount_spirit_and_spends_one_book_across_restart(self):
        """Keep all eight passive slots and the learning cost in sync after a retry."""
        quest = QUEST | {"items": [{"item_id": 11006, "quantity": 2}]}
        bag = {"slots": 4, "items": {"11006": {"max_stack": 10, "bound": True}}}
        factory = partial(GlobalGameServer, mount_spirit_mission=522)
        learn = example_body(10053, "mount_spirit_bash")

        def attempt(client, payload):
            client.send(10053, payload)
            return [(code, body) for code, body in self.replies(client) if code in (10408, 10397)]

        def check_skills(body):
            self.assertEqual(body, example_body(10397, "bash"))
            fields = list(scalar_fields(dict(scalar_fields(body))[2]))
            self.assertEqual([v for k, v in fields if k == 18], [1007, NONE, NONE])
            self.assertEqual([v for k, v in fields if k == 20], [4] + [NONE] * 7)
            self.assertEqual([v for k, v in fields if k == 21], [1] + [0] * 7)
            self.assertEqual([v for k, v in fields if k == 62], [1] + [0] * 7)
            self.assertEqual(dict(fields)[36], 24 + 37)

        role = None
        for restart in (False, True):
            with (
                self.serve(quest=quest, game_factory=factory, bag=bag, starting_stats=fixture.LAB_STARTING_STATS) as (
                    web,
                    game,
                ),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                self.take(client, 10003)
                if restart:
                    client.send(11271, integer(1, role))
                else:
                    role = self.create(client, "BashOwner")
                self.replies(client)
                client.send(10276, integer(1, 1))
                view = dict(self.replies(client))
                if restart:
                    check_skills(view[10397])
                else:
                    self.assertEqual(attempt(client, learn), [])
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=30 WHERE character_id=?", (role,))
                    client.send(11257, MISSION)
                    self.replies(client)
                    client.send(12895, MISSION)
                    self.assertIn(10408, dict(self.replies(client)))
                    self.assertEqual(attempt(client, learn), [])
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=35 WHERE character_id=?", (role,))
                    client.send(11280, example_body(11280, "fight"))
                    self.assertEqual(dict(self.replies(client))[11906], example_body(11906, "fighting"))
                    self.assertEqual(attempt(client, learn), [])
                    client.send(10086, example_body(10086, "open"))
                    self.assertEqual(dict(self.replies(client))[11906], example_body(11906, "fighting"))
                    with closing(web.connect()) as db:
                        self.assertEqual(
                            db.execute(
                                "SELECT quantity FROM global_bag WHERE character_id=? AND item_id=11006", (role,)
                            ).fetchone()[0],
                            2,
                        )
                    client.send(11280, example_body(11280, "recall"))
                    self.assertEqual(dict(self.replies(client))[11906], example_body(11906, "recalled"))
                    for invalid in (
                        example_body(10053, "normal_book_example"),
                        learn[:-1],
                        learn + integer(2, 4),
                        learn[:-1] + b"\x01",
                    ):
                        self.assertEqual(attempt(client, invalid), [])
                    with closing(web.connect()) as db:
                        db.execute("UPDATE global_bag SET item_id=11550 WHERE character_id=?", (role,))
                        db.commit()
                        self.assertEqual(attempt(client, learn), [])
                        db.execute("UPDATE global_bag SET item_id=11006 WHERE character_id=?", (role,))
                        db.commit()
                        for failure in ("ABORT, 'blocked'", "IGNORE"):
                            with self.subTest(failure=failure):
                                db.execute(f"""CREATE TRIGGER reject_bash BEFORE INSERT ON global_mount_spirit_skills
                                               BEGIN SELECT RAISE({failure}); END""")
                                self.assertEqual(attempt(client, learn), [])
                                self.assertEqual(db.execute("SELECT quantity FROM global_bag").fetchone()[0], 2)
                                db.execute("DROP TRIGGER reject_bash")
                    packets = attempt(client, learn)
                    self.assertEqual([code for code, _ in packets], [10408, 10397])
                    check_skills(packets[1][1])
                self.assertEqual(attempt(client, learn), [])
                with closing(web.connect()) as db:
                    self.assertEqual(db.execute("SELECT quantity FROM global_bag").fetchone()[0], 1)

    def test_dexterity_preserves_bash_book_and_blocks_a_second_lesson_in_the_same_slot(self):
        """Keep the original skill and its bonus through a retry and restart."""
        books = (11003, 11006)
        quest = QUEST | {"items": [{"item_id": item, "quantity": 1} for item in books]}
        bag = {"slots": 4, "items": {str(item): {"max_stack": 10, "bound": True} for item in books}}
        serve = partial(
            self.serve,
            quest=quest,
            game_factory=partial(GlobalGameServer, mount_spirit_mission=522),
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        role = None
        for restart in (False, True):
            with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                if restart:
                    client.send(11271, integer(1, role))
                else:
                    role = self.create(client, "AgileOwner")
                self.replies(client)
                client.send(10276, integer(1, 1))
                packets = dict(self.replies(client))
                if not restart:
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=34 WHERE character_id=?", (role,))
                    client.send(11257, MISSION)
                    self.replies(client)
                    client.send(12895, MISSION)
                    self.assertEqual(sum(code == 10408 for code, _ in self.replies(client)), 2)
                    client.send(10053, example_body(10053, "dexterity"))
                    self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=35 WHERE character_id=?", (role,))
                    client.send(10053, example_body(10053, "dexterity"))
                    packets = dict(self.replies(client))
                    self.assertIn(10408, packets)
                fields = list(scalar_fields(dict(scalar_fields(packets[10397]))[2]))
                self.assertEqual([v for k, v in fields if k == 20], [1] + [NONE] * 7)
                self.assertEqual(dict(fields)[46], 2)
                self.assertEqual(dict(fields)[36], 24)
                for case in ("dexterity", "mount_spirit_bash"):
                    client.send(10053, example_body(10053, case))
                    self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                with closing(web.connect()) as db:
                    items = db.execute("SELECT item_id, quantity FROM global_bag WHERE character_id=?", (role,))
                    self.assertEqual([tuple(row) for row in items], [(11006, 1)])

    def test_replace_magic_burst_with_support(self):
        """Debit a book and remover exactly once and replace the old stat on restart."""
        books = (11007, 11009, 10019)
        quest = QUEST | {"items": [{"item_id": item, "quantity": 1} for item in books]}
        bag = {"slots": 4, "items": {str(item): {"max_stack": 10, "bound": True} for item in books}}
        serve = partial(
            self.serve,
            quest=quest,
            game_factory=partial(GlobalGameServer, mount_spirit_mission=522),
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        swap = example_body(10589, "support")

        def assert_roster(packet, skill, bonus, absent):
            fields = list(scalar_fields(dict(scalar_fields(packet))[2]))
            self.assertEqual([v for k, v in fields if k == 20], [skill] + [NONE] * 7)
            self.assertEqual(dict(fields)[bonus], 37)
            self.assertNotIn(absent, dict(fields))
            self.assertEqual(dict(fields)[36], 24)

        role = None
        for restart in (False, True):
            with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                if restart:
                    client.send(11271, integer(1, role))
                else:
                    role = self.create(client, "Supporter")
                self.replies(client)
                client.send(10276, integer(1, 1))
                view = dict(self.replies(client))
                if not restart:
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=35 WHERE character_id=?", (role,))
                    client.send(11257, MISSION)
                    self.replies(client)
                    client.send(12895, MISSION)
                    self.assertEqual(sum(code == 10408 for code, _ in self.replies(client)), 3)
                    client.send(10053, integer(1, 9308) + integer(2, 5) + integer(3, 0))
                    assert_roster(dict(self.replies(client))[10397], 5, 37, 39)
                    client.send(11280, example_body(11280, "fight"))
                    self.assertIn(11906, dict(self.replies(client)))
                    client.send(10589, swap)
                    self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                    client.send(11280, example_body(11280, "recall"))
                    self.assertIn(11906, dict(self.replies(client)))
                    for invalid in (
                        integer(1, 1) + integer(2, 5) + integer(3, 7),
                        integer(1, 9308) + integer(2, 5) + integer(3, 5),
                        integer(1, 9308) + integer(2, 5) + integer(3, 4),
                        swap + integer(3, 7),
                        integer(1, 9308) + integer(2, 4) + integer(3, 7),
                    ):
                        client.send(10589, invalid)
                        self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_bag SET item_id=11006 WHERE item_id=10019")
                    client.send(10589, example_body(10589, "support"))
                    self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                    with closing(web.connect()) as db, db:
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 2)
                        db.execute("UPDATE global_bag SET item_id=10019 WHERE item_id=11006")
                    client.send(10589, example_body(10589, "support"))
                    packets = self.replies(client)
                    self.assertEqual(sum(code == 10408 for code, _ in packets), 2)
                    view = dict(packets)
                assert_roster(view[10397], 7, 39, 37)
                client.send(10589, example_body(10589, "support"))
                self.assertFalse({10408, 10397}.intersection(dict(self.replies(client))))
                with closing(web.connect()) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)

    def test_receive_select_and_recall_after_relogin(self):
        """Require the level, the completed quest and the owned GUID for Fight."""
        with self.world() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "SpiritOwner")
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12035]))[247], 1)
            client.send(10086)
            self.assertNotIn(10397, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(10086, integer(1, 1))
            self.assertTrue({12828, 10397, 11906}.isdisjoint(dict(self.replies(client))))
            client.send(10086, example_body(10086, "open"))
            initial = dict(self.replies(client))
            self.assertEqual(initial[12828], example_body(12828, "four_slots"))
            self.assertEqual(initial[11906], example_body(11906, "recalled"))
            self.assertEqual(list(scalar_fields(initial[10397])), [(3, 1)])
            for level in (29, 30):
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level=? WHERE character_id=?", (level, role))
                client.send(11257, example_body(11257, "mount_spirit"))
                case = "accepted" if level == 30 else "below_level"
                self.assertEqual(dict(self.replies(client))[10482], example_body(10482, case))
            client.send(11280, integer(1, 9308))
            self.assertNotIn(11906, dict(self.replies(client)))
            client.send(12895, example_body(12895, "mount_spirit"))
            earned = dict(self.replies(client))
            self.assertEqual(earned[12550], example_body(12550, "turned_in"))
            sync = earned[10397]
            self.assertEqual(sync, example_body(10397, "earned"))
            roster = dict(scalar_fields(sync))
            self.assertEqual((roster[1], roster[3]), (0, 0))
            fairy = dict(scalar_fields(roster[2]))
            self.assertEqual((fairy[2], fairy[4], fairy[6], fairy[26]), (8, b"Mount Spirit", 1, 48))
            self.assertEqual([v for k, v in scalar_fields(roster[2]) if k == 18], [1007, NONE, NONE])
            self.assertIn(81, fairy)
            guid = fairy[1]
            client.send(12895, example_body(12895, "mount_spirit"))
            duplicate = dict(self.replies(client))
            self.assertEqual(duplicate[12550], example_body(12550, "duplicate"))
            self.assertNotIn(10397, duplicate)
            client.send(11280, example_body(11280, "fight"))
            self.assertEqual(dict(self.replies(client))[11906], example_body(11906, "fighting"))
            for invalid in (b"", b"\x08\x80", integer(1, guid + 1), integer(1, NONE) * 2, integer(2, NONE)):
                client.send(11280, invalid)
                self.assertNotIn(11906, dict(self.replies(client)))

        for expected in (guid, NONE):
            with self.world() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.replies(client)
                client.send(10276, integer(1, 1))
                packets = dict(self.replies(client))
                self.assertEqual(packets[11906], example_body(11906, "fighting" if expected == guid else "recalled"))
                self.assertEqual(dict(scalar_fields(packets[10397])), roster)
                if expected == guid:
                    client.send(11280, example_body(11280, "recall"))
                    self.assertEqual(dict(self.replies(client))[11906], example_body(11906, "recalled"))

    def test_tracker_opens_only_for_eligible_characters(self):
        """Start the quest once on entry at level 30 without granting the reward."""
        with self.world() as (web, game):
            for key, level in ((fixture.TEST_KEY, 29), (fixture.OTHER_KEY, 30)):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, "Recruit" + ("A" if level == 29 else "B"))
                    self.replies(client)
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level=? WHERE character_id=?", (level, role))
                    client.send(10276, integer(1, 1))
                    replies = dict(self.replies(client))
                    missions = [
                        dict(scalar_fields(entry))[1] for tag, entry in scalar_fields(replies[11306]) if tag == 1
                    ]
                    self.assertEqual(missions, [522] if level == 30 else [])
                    self.assertEqual(dict(scalar_fields(replies[10397])), {3: 0})
                    client.send(12895, MISSION)
                    self.assertEqual(10397 in dict(self.replies(client)), level == 30)

    def test_unknown_mission_is_rejected(self):
        """Reject a dangling quest reference before the world starts."""
        with self.assertRaises(ValueError), self.world(523):
            self.fail("An unknown reward mission must not start")
