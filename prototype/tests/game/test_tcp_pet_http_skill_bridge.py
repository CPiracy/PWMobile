"""Check shared role inventory between authored TCP and HTTP pet routes.

This test uses synthetic IDs and an authored mission reward. It verifies the
storage bridge only; it does not identify a real game's book source.
"""

import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
from test_global_game import TEST_KEY, integer, position, request, scalar_fields

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.local_campaign import CONTENT


class TcpPetHttpSkillBridgeTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    flush_commands = fixture.GlobalGameTest.flush_commands
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_tcp_tame_and_mission_book_are_shared_with_http_learning(self):
        """Teach the captured pet once with the book earned by its owner."""

        def read_until(client, expected):
            for _ in range(24):
                packet = client.receive()
                self.assertIsNotNone(packet)
                if packet[0] == expected:
                    return packet
                if packet[0] == 1:
                    client.send(2)
                else:
                    self.assertIn(packet[0], {10615, 10756, 10870, 11606, 12261})
            self.fail(f"Missing message {expected}")

        scene_id, mission_id = 930101, 8188
        tame_npc, quest_npc, pet_data, book_id = 930102, 930103, 930104, 930105
        skill_key = str(book_id)
        spawn = (0.0, 0.0, 0.0)
        scene = Scene(
            scene_id,
            spawn,
            npcs=(
                SceneNpc(tame_npc, 930106, spawn, 1, 0),
                SceneNpc(quest_npc, 930107, spawn, 1, 0),
            ),
            practice_pet={
                "role_id": 1,
                "data_id": pet_data,
                "name": "Test Sproutfin",
                "tame_target_id": tame_npc,
            },
        )
        quest = {
            "scene_class": scene_id,
            "mission_id": mission_id,
            "npc": {"data_id": 930107, "position": [0, 0, 0], "radius": 1},
            "action": {"position": [3, 0, 0], "radius": 0.5, "requires_interaction": True},
            "items": [{"item_id": book_id, "quantity": 1}],
        }
        bag = {"slots": 2, "items": {str(book_id): {"max_stack": 5, "bound": True}}}
        book_profile = {
            skill_key: {
                "item_id": book_id,
                "pet_data_id": pet_data,
                "skill_id": "test-sprout-sense",
                "slot": "forage",
            }
        }
        tame = integer(1, 51301) + integer(2, tame_npc)
        scene_config = {587: 0, 682: 513, 687: 511}

        with patch.dict(CONTENT, {"practice_pet_skill_books": book_profile}):
            with self.serve(
                scene, quest=quest, bag=bag, game_factory=partial(GlobalGameServer, scene_players=True)
            ) as (web, game):
                status, session = request(web.server_port, "POST", "/session", TEST_KEY)
                self.assertEqual(status, 201)
                http_token = session["token"]
                status, ticket_response = request(web.server_port, "POST", "/game/tickets", http_token, {})
                self.assertEqual(status, 201)
                ticket = ticket_response["ticket"]
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role_id = self.create(client, "TcpHttpPetBridge")
                    self.read_scene(client, role_id, class_id=scene_id, config=scene_config)
                    self.assertEqual(self.take(client, 12852), {2: 0, 3: 1})
                    client.send(10276, integer(1, 1))
                    read_until(client, 11306)
                    client.send(12890, tame)
                    packet = read_until(client, 12852)
                    roster = dict(scalar_fields(packet[1]))
                    self.assertEqual({field: roster[field] for field in (2, 3)}, {2: 0, 3: 1})
                    self.assertEqual(self.take(client, 10662), {1: pet_data})
                    self.flush_commands(client)

                    mission = integer(1, mission_id)
                    client.send(11257, mission)
                    self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                    client.send(13032, position((3.0, 0.0, 0.0)))
                    client.send(12040, mission + integer(2, 0) + integer(3, 2))
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                    client.send(13032, position(spawn))
                    client.send(12895, mission)
                    self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                    reward = dict(scalar_fields(self.take(client, 10408)[3]))
                    self.assertEqual((reward[1], reward[3]), (book_id, 1))
                    self.flush_commands(client)

                with closing(web.connect()) as database:
                    self.assertEqual(
                        tuple(
                            database.execute(
                                "SELECT item_id, quantity FROM global_bag WHERE character_id = ?",
                                (role_id,),
                            ).fetchone()
                        ),
                        (book_id, 1),
                    )

                status, manifest = request(web.server_port, "GET", "/bootstrap")
                self.assertEqual(status, 200)
                status, response = request(
                    web.server_port,
                    "POST",
                    "/world/enter",
                    http_token,
                    {
                        "character_id": role_id,
                        "locale": "EN",
                        "resource_revision": manifest["resource_revision"],
                    },
                )
                self.assertEqual(status, 200, response)
                body = {
                    "character_id": role_id,
                    "request_id": "bridge-learn-book",
                    "action": "learn_companion_skill",
                    "target": skill_key,
                }
                status, learned = request(web.server_port, "POST", "/world/action", http_token, body)
                self.assertEqual(status, 200, learned)
                self.assertEqual(learned["practice_pet"]["skill"], {"id": "test-sprout-sense", "slot": "forage"})
                self.assertEqual(request(web.server_port, "POST", "/world/action", http_token, body), (200, learned))

                body["request_id"] = "bridge-relearn-second-request"
                self.assertEqual(
                    request(web.server_port, "POST", "/world/action", http_token, body),
                    (409, {"error": "companion_skill_slot_occupied"}),
                )
                with closing(web.connect()) as database:
                    self.assertIsNone(
                        database.execute(
                            "SELECT 1 FROM global_bag WHERE character_id = ? AND item_id = ?",
                            (role_id, book_id),
                        ).fetchone()
                    )
                    self.assertEqual(
                        tuple(
                            database.execute(
                                "SELECT skill_id, skill_slot FROM global_practice_tames WHERE character_id = ?",
                                (role_id,),
                            ).fetchone()
                        ),
                        ("test-sprout-sense", "forage"),
                    )

                status, ticket_response = request(web.server_port, "POST", "/game/tickets", http_token, {})
                self.assertEqual(status, 201)
                ticket = ticket_response["ticket"]
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role_id))
                    self.take(client, 12354)
                    self.read_scene(client, role_id, class_id=scene_id, config=scene_config)
                    roster = self.take(client, 12852)
                    self.assertEqual({field: roster[field] for field in (2, 3)}, {2: 0, 3: 1})
                    pet = dict(scalar_fields(roster[1]))
                    self.assertEqual((pet[1], pet[4]), (pet_data, b"Test Sproutfin"))
                status, response = request(
                    web.server_port,
                    "POST",
                    "/world/enter",
                    http_token,
                    {
                        "character_id": role_id,
                        "locale": "EN",
                        "resource_revision": manifest["resource_revision"],
                    },
                )
                self.assertEqual(status, 200, response)
                state = request(web.server_port, "GET", "/world/state", http_token)[1]
                self.assertEqual(state["practice_pet"]["skill"], {"id": "test-sprout-sense", "slot": "forage"})


if __name__ == "__main__":
    unittest.main()
