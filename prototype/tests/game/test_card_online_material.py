"""Verify live backpack updates for HTTP card upgrades."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields


class CardOnlineMaterialTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_card_upgrade_publishes_material_change_only_after_commit(self):
        """Publish the remaining quantity only after saving the upgrade."""
        card_guid, card_id, material_id = 74091011, 74092, 74093
        profile = {
            "role_id": 1,
            "guid": card_guid,
            "card_id": card_id,
            "slots": [0],
            "upgrade": {"item_id": material_id, "quantity": 3},
        }
        bag = {"slots": 1, "items": {str(material_id): {"max_stack": 10, "bound": True}}}
        factory = partial(GlobalGameServer, card_formations=profile)
        path = "/characters/1/card-formation"
        upgrade = {"action": "upgrade"}

        with self.serve(game_factory=factory, bag=bag) as (web, game):
            token, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role_id = self.create(client, "OnlineCard")
                self.assertEqual(role_id, 1)
                self.read_scene(client, role_id, config={587: 0, 1306: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(10498, integer(1, 0) + integer(2, card_guid) + integer(4, 0) * 2)
                self.assertIn(11656, dict(self.replies(client)))
                self.assertTrue(game.grant_item("local", role_id, material_id, 5))
                initial_updates = [packet for packet in self.replies(client) if packet[0] == 10408]
                self.assertEqual(len(initial_updates), 1)
                material_fields = dict(scalar_fields(initial_updates[0][1]))
                stored = dict(scalar_fields(material_fields[3]))
                self.assertEqual((stored[1], stored[3], stored[4]), (material_id, 1, 5))

                with closing(web.connect()) as database, database:
                    database.execute("""
                        CREATE TRIGGER skip_online_card_rank BEFORE INSERT ON global_card_formation_rank
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                self.assertEqual(
                    fixture.request(web.server_port, "POST", path, token, upgrade),
                    (503, {"error": "storage_unavailable"}),
                )
                self.assertNotIn(10408, dict(self.replies(client)))
                self.assertEqual(
                    fixture.request(web.server_port, "GET", path, token),
                    (
                        200,
                        {
                            "guid": card_guid,
                            "card_id": card_id,
                            "rank": 0,
                            "equipped_slot": 0,
                        },
                    ),
                )
                with closing(web.connect()) as database, database:
                    self.assertEqual(
                        database.execute(
                            "SELECT quantity FROM global_bag WHERE character_id = ?",
                            (role_id,),
                        ).fetchone()[0],
                        5,
                    )
                    database.execute("DROP TRIGGER skip_online_card_rank")

                state = {"guid": card_guid, "card_id": card_id, "rank": 1, "equipped_slot": 0}
                self.assertEqual(fixture.request(web.server_port, "POST", path, token, upgrade), (200, state))
                updates = [packet for packet in self.replies(client) if packet[0] == 10408]
                self.assertEqual(len(updates), 1)
                updated_fields = dict(scalar_fields(updates[0][1]))
                remaining = dict(scalar_fields(updated_fields[3]))
                self.assertEqual((updated_fields[1], updated_fields[2]), (0, 0))
                self.assertEqual(
                    (remaining[1], remaining[2], remaining[3], remaining[4]), (material_id, stored[2], 1, 2)
                )
