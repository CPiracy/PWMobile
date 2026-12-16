"""Exercise earned companion deployments and their Fate group bonuses."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from test_local_world import TEST_KEY, request

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields


class FateCompanionDeploymentTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_deploy_requires_earned_companion_and_scales_each_complete_preset_group(self):
        """Compare TCP Stats to the HTTP loadout across deployment, preset changes and restart."""
        first, second, charm, dust = 9201, 9202, 71001, 71002
        missions = {str(first): 7501, str(second): 7502}
        quests = [
            {
                "mission_id": mission,
                "scene_class": 11,
                "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                "action": {"complete_on_accept": True},
            }
            for mission in missions.values()
        ]
        profile = {
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "resonance_strength": 5,
            "upgrade": {"item_id": dust, "quantity": 1, "strength": 7},
            "slot_companions": {"2": 1},
            "companion_rates": {str(first): 30, str(second): 80},
        }
        bag = {
            "slots": 3,
            "items": {str(charm): {"max_stack": 1, "bound": True}, str(dust): {"max_stack": 1, "bound": True}},
        }
        factory = partial(GlobalGameServer, fate_presets=True, fate_charms=profile, eidolon_missions=missions)
        serve = partial(
            self.serve, game_factory=factory, quest=quests, bag=bag, starting_stats=fixture.LAB_STARTING_STATS
        )

        def check_bonus(expected):
            """Compare the active set with the strength received by the connected role."""
            self.assertEqual(request(web.server_port, "GET", path, token)[1]["strength_bonus"], expected)
            client.send(12356)
            stats = dict(scalar_fields(self.take(client, 10333)[1]))
            self.assertEqual(stats[13], 7 + expected)

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "FateCompanion")
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                self.assertTrue(game.grant_item("local", role, charm, 2))
                path = f"/characters/{role}/fate-charms"
                with closing(web.connect()) as database:
                    guids = [
                        row[0]
                        for row in database.execute(
                            "SELECT guid FROM global_bag WHERE character_id = ? ORDER BY guid", (role,)
                        )
                    ]
                self.assertEqual(
                    request(
                        web.server_port,
                        "POST",
                        path,
                        token,
                        {
                            "action": "equip",
                            "slot": 2,
                            "preset": 0,
                            "guid": guids[1],
                        },
                    )[0],
                    409,
                )
                self.assertEqual(
                    request(web.server_port, "POST", path, token, {"action": "deploy", "position": 1, "guid": first})[
                        0
                    ],
                    409,
                )

                for mission in missions.values():
                    payload = integer(1, mission)
                    client.send(11257, payload)
                    self.assertIn(10482, dict(self.replies(client)))
                    client.send(12895, payload)
                    self.replies(client)

                deploy = {"action": "deploy", "position": 1, "guid": second}
                self.assertEqual(request(web.server_port, "POST", path, token, deploy)[0], 200)
                for slot, guid in enumerate(guids, 1):
                    self.assertEqual(
                        request(
                            web.server_port,
                            "POST",
                            path,
                            token,
                            {
                                "action": "equip",
                                "slot": slot,
                                "preset": 0,
                                "guid": guid,
                            },
                        )[0],
                        200,
                    )
                check_bonus(14)
                for companion, bonus in ((None, 8), (first, 10)):
                    change = deploy | {"guid": companion}
                    self.assertEqual(request(web.server_port, "POST", path, token, change)[0], 200)
                    check_bonus(bonus)
                client.send(12723, integer(1, 1))
                self.assertEqual(self.take(client, 10525)[5], 1)
                check_bonus(0)

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10525]))[5], 1)
                check_bonus(0)
                client.send(12723, integer(1, 0))
                self.assertEqual(self.take(client, 10525)[5], 0)
                check_bonus(10)
                state = request(web.server_port, "GET", path, token)[1]
                self.assertEqual(state["companions"], {"1": first})
                self.assertEqual(state["slots"], {"1": guids[0], "2": guids[1]})
