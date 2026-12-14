"""Earn the charm and upgrade materials through a quest before using them."""

from functools import partial
import unittest

from global_game import GlobalGameServer
from global_inventory import item_message
from global_wire import integer, scalar_fields
import test_global_game as fixture
import test_global_practice as practice
from test_local_world import TEST_KEY, request


class FateQuestRewardTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_quest_items_are_usable_for_one_upgrade_and_resonance_after_relogin(self):
        charm, dust, mission = 71001, 71002, 7103
        profile = {"slots": {"1": [charm], "2": [charm]}, "strength": 3, "resonance_strength": 5,
                   "slot_missions": {"2": mission},
                   "upgrade": {"item_id": dust, "quantity": 2, "strength": 7}}
        bag = {"slots": 3, "items": {str(charm): {"max_stack": 1, "bound": True},
                                     str(dust): {"max_stack": 2, "bound": True}}}
        quest = {"mission_id": mission, "scene_class": 11,
                 "npc": {"data_id": 71004, "position": list(fixture.SPAWN), "radius": 1},
                 "action": {"complete_on_accept": True},
                 "items": [{"item_id": charm, "quantity": 2}, {"item_id": dust, "quantity": 2}]}
        factory = partial(GlobalGameServer, fate_presets=True, fate_charms=profile)
        serve = partial(self.serve, game_factory=factory, quest=quest, bag=bag,
                        starting_stats=fixture.LAB_STARTING_STATS)
        with self.assertRaises(ValueError), self.serve(game_factory=factory, bag=bag):
            self.fail("A dependent slot needs an available mission")
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestCharm")
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11257, integer(1, mission))
                self.assertIn(10482, dict(self.replies(client)))
                client.send(12895, integer(1, mission))
                rewards = self.replies(client)
                items = [dict(scalar_fields(dict(scalar_fields(payload))[3]))
                         for message, payload in rewards if message == 10408]
                self.assertCountEqual([(item[1], item[4]) for item in items], [(charm, 1), (charm, 1), (dust, 2)])
                first, second = [item[2] for item in items if item[1] == charm]
                self.assertNotEqual(first, second)
                client.send(12895, integer(1, mission))
                self.assertNotIn(10408, dict(self.replies(client)))
                path = f"/characters/{role}/fate-charms"
                for slot, guid in enumerate((first, second), 1):
                    change = {"action": "equip", "slot": slot, "preset": 0, "guid": guid}
                    self.assertEqual(request(web.server_port, "POST", path, token, change)[0], 200)
                upgrade = {"action": "upgrade", "guid": first}
                self.assertEqual(request(web.server_port, "POST", path, token, upgrade)[0], 200)
                dust_slot, = [dict(scalar_fields(body))[2] for message, body in rewards
                              if message == 10408 and dict(scalar_fields(dict(scalar_fields(body))[3]))[1] == dust]
                self.assertEqual([body for message, body in self.replies(client) if message == 10408],
                                 [item_message(dust_slot, None)])
                self.assertEqual(request(web.server_port, "POST", path, token, upgrade | {"guid": second})[0], 409)
                self.assertNotIn(10408, dict(self.replies(client)))
        with serve() as (web, game):
            token, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(request(web.server_port, "GET", path, token), (200, {
                "preset": 0, "slots": {"1": first, "2": second}, "upgraded": [first], "strength_bonus": 18,
            }))
            self.assertEqual(game.role_with_display_stats(game.role("local", role))["strength"], 25)
