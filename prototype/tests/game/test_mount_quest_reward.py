"""Verify a quest reward can unlock, equip, ride and restore a mount."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from loopback_client import assert_game_config
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_mount_skins import MountSkin

ITEM_ID = 970001
FASHION_ID = 970002
MOUNT_ID = 970003
MISSION_ID = 7701
NPC_ID = 970005
COLOR_ID = 17
COMPOSED_COLOR = 100_000_000 + COLOR_ID


class MountQuestRewardTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_quest_reward_item_unlocks_riding_and_restores_after_reentry(self):
        """Consume a quest token and recover both appearance and riding after restart."""
        scene = Scene(11, fixture.SPAWN, mount_min_level=1)
        mount = MountSkin(FASHION_ID, 0, COLOR_ID, 50, auto_mount_id=MOUNT_ID)
        bag = BagProfile(
            4,
            {ITEM_ID: BagItem(1, True, mount_skin=mount)},
            mount_skins_enabled=True,
            mount_ids_by_fashion={FASHION_ID: MOUNT_ID},
        )
        quest = {
            "mission_id": MISSION_ID,
            "scene_class": scene.class_id,
            "npc": {"data_id": NPC_ID, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": ITEM_ID, "quantity": 1}],
        }
        factory = partial(GlobalGameServer, scene_players=True)
        serve = partial(
            self.serve, scene, quest=quest, bag=bag, game_factory=factory, starting_stats=fixture.LAB_STARTING_STATS
        )
        config = {587: 0, 801: 1}
        no_mount = 2**64 - 1

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestMount")
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                initial = self.replies(client)
                self.assertIn(10431, dict(initial))
                self.assertEqual(dict(scalar_fields(dict(initial)[12336])), {1: 0, 2: no_mount})
                client.send(12826, integer(1, MOUNT_ID))
                self.assertNotIn(12299, dict(self.replies(client)))

                client.send(11257, integer(1, MISSION_ID))
                self.assertIn(10482, dict(self.replies(client)))
                client.send(12895, integer(1, MISSION_ID))
                rewards = self.replies(client)
                bag_updates = [
                    dict(scalar_fields(dict(scalar_fields(body))[3])) for opcode, body in rewards if opcode == 10408
                ]
                self.assertEqual(len(bag_updates), 1)
                self.assertEqual((bag_updates[0][1], bag_updates[0][4]), (ITEM_ID, 1))
                guid = bag_updates[0][2]

                client.send(10894, integer(1, 0) + integer(2, guid) + integer(3, 1))
                use_result = self.replies(client)
                self.assertEqual(
                    dict(use_result)[12299],
                    integer(1, role) + integer(2, MOUNT_ID) + integer(3, FASHION_ID) + integer(4, -1),
                )
                self.assertIn(13062, dict(use_result))
                self.assertIn(10408, dict(use_result))
                with closing(web.connect()) as database:
                    self.assertIsNone(
                        database.execute(
                            "SELECT 1 FROM global_bag WHERE character_id = ? AND guid = ?",
                            (role, guid),
                        ).fetchone()
                    )

                client.send(12826, integer(1, MOUNT_ID))
                self.assertEqual(
                    self.take(client, 12299),
                    {
                        1: role,
                        2: MOUNT_ID,
                        3: FASHION_ID,
                        4: COMPOSED_COLOR,
                    },
                )
                with closing(web.connect()) as database:
                    owned = database.execute(
                        """
                        SELECT fashion_id, auto_mount_id, riding, expires_at
                        FROM global_mount_skins WHERE character_id = ?
                    """,
                        (role,),
                    ).fetchone()
                    self.assertEqual(tuple(owned), (FASHION_ID, MOUNT_ID, 1, 0))

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                assert_game_config(self, client, config)
                self.assertEqual(self.take(client, 10954)[5], role)
                player = self.take(client, 12507)
                self.assertEqual(
                    (player[4], player[7], player[58], player[59]), (role, MOUNT_ID, FASHION_ID, COMPOSED_COLOR)
                )
                client.send(10276, integer(1, 1))
                restored = self.replies(client)
                self.assertIn(10431, dict(restored))
                self.assertEqual(dict(scalar_fields(dict(restored)[12336])), {1: MOUNT_ID, 2: MOUNT_ID})
                with closing(web.connect()) as database:
                    owned = database.execute(
                        """
                        SELECT fashion_id, auto_mount_id, riding, expires_at
                        FROM global_mount_skins WHERE character_id = ?
                    """,
                        (role,),
                    ).fetchone()
                    self.assertEqual(tuple(owned), (FASHION_ID, MOUNT_ID, 1, 0))
