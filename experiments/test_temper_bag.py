"""Exercise authored artifact storage on ordinary backpack sorting."""

from contextlib import closing
from functools import partial
import unittest

from global_artifacts import ArtifactPack
from global_game import GlobalGameServer
from global_inventory import load_bag, parse_bag
from global_wire import blob, integer
from protocol.examples import example_body
from test_global_artifacts import SYNC_CONFIG
import test_global_game as fixture
import test_global_practice as practice


class TemperBagTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_storage_needs_a_unique_shard_and_active_record(self):
        bag = parse_bag({"slots": 4, "items": {"130617": {"max_stack": 999, "bound": True}}})
        rule = {"item_id": 130617, "capacity": 100}
        artifact = {"minimum_level": 79, "quality": 0, "color": 3, "base_level": 2, "temper": rule}
        active = artifact | {"initial_sync_level": 1}
        for entries in ({"17": artifact}, {"17": active, "18": active},
                        {"17": active | {"temper": rule | {"capacity": 0}}},
                        {"17": active | {"temper": rule | {"minimum_server_level": False}}},
                        {"17": active | {"temper": rule | {"item_id": 130618}}}):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                ArtifactPack.parse({"capacity": 4, "artifacts": entries}, bag)

    def test_sort_respects_each_artifacts_world_level_after_restarts(self):
        profile = {"capacity": 4, "artifacts": {
            str(data_id): {"minimum_level": 79, "quality": 0, "color": 3, "base_level": 2,
                           "initial_sync_level": 2, "temper": {"item_id": item, "capacity": 100,
                                                              "minimum_server_level": minimum}}
            for data_id, item, minimum in [(17, 130617, 125), (18, 130618, 365)]}}
        bag = {"slots": 4, "items": {str(item): {"max_stack": 999, "bound": True} for item in (130617, 130618)}}
        factory = partial(GlobalGameServer, artifacts=profile)
        for level in (None, 124, 125, 364, 365):
            options = {}
            if level is not None:
                options = {"progression": {"1": {"exp_required": 41, "stat_increases": {"max_hp": 11}}},
                           "level_gate": {"max_auto_level": 1, "server_level": level, "season_prepare_start_level": 2,
                                          "unlock_time": 100, "required_mission": None}}
            with (self.subTest(level=level),
                  self.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory,
                             **options) as (web, game), closing(web.connect()) as db):
                if level is None:
                    role = game.create_role("local", "WorldBag", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    for pos, item in enumerate((130617, 130618)):
                        self.assertTrue(game.prepare_artifact("local", role, pos, 17 + pos))
                        self.assertTrue(game.grant_item("local", role, item, 102))
                    with db:
                        db.execute("UPDATE global_role_stats SET level = 79")
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.replies(client)
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    client.send(10562, example_body(10562, "sort_temper_shards"))
                    self.assertEqual(12789 in dict(self.replies(client)), level in (125, 365))
                    self.assertEqual({s.item_id: s.quantity for s in load_bag(db, role).values()},
                                     {130617: 2 if (level or 0) >= 125 else 102, 130618: 2 if level == 365 else 102})

    def test_only_owned_artifact_takes_shards_up_to_its_limit(self):
        shard, other = 130617, 130618
        profile = {"capacity": 4, "artifacts": {
            str(data_id): {"minimum_level": 79, "quality": 0, "color": 3, "base_level": 2,
                           "initial_sync_level": 2, "temper": {"item_id": item, "capacity": 100}}
            for data_id, item in [(17, shard), (18, other)]}}
        bag = {"slots": 4, "items": {str(item): {"max_stack": 999, "bound": True} for item in (shard, other)}}
        factory = partial(GlobalGameServer, artifacts=profile)
        expected = blob(1, integer(1, 17) + integer(2, 1) + integer(3, 2) + integer(6, 100)) + integer(2, 0)
        for restored in (False, True):
            with (self.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (web, game),
                  closing(web.connect()) as db):
                if not restored:
                    role = game.create_role("local", "TemperBag", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    self.assertTrue(game.prepare_artifact("local", role, 0, 17))
                    for item in (shard, other):
                        self.assertTrue(game.grant_item("local", role, item, 102))
                    with db:
                        db.execute("UPDATE global_role_stats SET level = 78")
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, level=79 if restored else 78, config=SYNC_CONFIG)
                    client.send(10276, integer(1, 1))
                    packets = dict(self.replies(client))
                    if restored:
                        self.assertEqual(packets[12789], expected)
                        self.assertEqual(load_bag(db, role), remaining)
                        break
                    client.send(10562, example_body(10562, "sort_temper_shards"))
                    self.assertNotIn(12789, dict(self.replies(client)))
                    with db:
                        db.execute("UPDATE global_role_stats SET level = 79")
                    client.send(10562, integer(1, 0) + integer(2, 1) + integer(3, 9) + integer(4, 0))
                    self.assertNotIn(12789, dict(self.replies(client)))
                    self.assertEqual(sum(s.quantity for s in load_bag(db, role).values()), 204)
                    with db:
                        db.execute("""CREATE TRIGGER skip_temper BEFORE INSERT ON global_artifact_shards
                                      BEGIN SELECT RAISE(IGNORE); END""")
                    before = tuple(db.iterdump())
                    client.send(10562, example_body(10562, "sort_temper_shards"))
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(db.iterdump()), before)
                    db.execute("DROP TRIGGER skip_temper")
                    client.send(10562, example_body(10562, "sort_temper_shards"))
                    self.assertEqual(dict(self.replies(client))[12789], expected)
                    remaining = load_bag(db, role)
                    self.assertEqual({s.item_id: s.quantity for s in remaining.values()}, {shard: 2, other: 102})
                    client.send(10562, example_body(10562, "sort_temper_shards"))
                    self.assertNotIn(12789, dict(self.replies(client)))
                    self.assertEqual(load_bag(db, role), remaining)
