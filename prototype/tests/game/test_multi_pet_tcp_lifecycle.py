"""Exercise collection of two pets through native capture and selection routes."""

import unittest
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from test_global_game import TEST_KEY, integer, scalar_fields

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.local_campaign import CONTENT


class MultiPetTcpLifecycleTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    ticket = fixture.GlobalGameTest.ticket
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_two_pets_are_captured_selected_and_restored_over_tcp(self):
        first_scene, second_scene = 931101, 931102
        first_pet, second_pet = 931111, 931112
        first_target, second_target, quest_npc = 931121, 931122, 931123
        mission_id, book_id, food_id, food_group = 8190, 931125, 931126, 72
        spawn_a, spawn_b = (0.0, 0.0, 0.0), (12.0, 0.0, 4.0)
        config = {587: 0, 682: 513, 687: 511}
        food = {"group_id": food_group, "item_id": food_id, "increase": 25, "max_hunger": 100}
        first = Scene(
            first_scene,
            spawn_a,
            exit_to=second_scene,
            npcs=(SceneNpc(first_target, first_pet, spawn_a, 1, 0),),
            practice_pet={
                "role_id": 1,
                "data_id": first_pet,
                "name": "Copperwing",
                "tame_target_id": first_target,
                "food": food,
            },
        )
        second = Scene(
            second_scene,
            spawn_b,
            exit_to=first_scene,
            npcs=(SceneNpc(second_target, second_pet, spawn_b, 1, 0), SceneNpc(quest_npc, 931127, spawn_b, 1, 0)),
            practice_pet={
                "role_id": 1,
                "data_id": second_pet,
                "name": "Mossfin",
                "tame_target_id": second_target,
                "food": food,
            },
        )
        quest = {
            "scene_class": second_scene,
            "mission_id": mission_id,
            "npc": {"data_id": 931127, "position": list(spawn_b), "radius": 1},
            "action": {"position": list(spawn_b), "radius": 0.5, "requires_interaction": True},
            "items": [{"item_id": book_id, "quantity": 1}, {"item_id": food_id, "quantity": 1}],
        }
        bag = {
            "slots": 4,
            "items": {
                str(book_id): {"max_stack": 1, "bound": True},
                str(food_id): {"max_stack": 3, "bound": True},
            },
        }
        book_profile = {
            str(book_id): {
                "item_id": book_id,
                "pet_data_id": first_pet,
                "skill_id": "copperwing-sense",
                "slot": "forage",
            }
        }
        serve = partial(
            self.serve,
            first,
            extra_scenes=(second,),
            game_factory=partial(GlobalGameServer, scene_players=True),
            quest=quest,
            bag=bag,
        )

        def capture(client, target_id, species, count):
            client.send(12890, integer(1, 51301) + integer(2, target_id))
            packets = self.replies(client)
            (roster,) = (list(scalar_fields(body)) for message, body in packets if message == 12852)
            pets = [dict(scalar_fields(value)) for tag, value in roster if tag == 1]
            self.assertIn(species, {pet[1] for pet in pets})
            self.assertEqual((dict(roster).get(2), dict(roster).get(3)), (0, count))
            self.assertEqual(
                dict(scalar_fields(next(body for message, body in packets if message == 10662))), {1: species}
            )
            return {pet[1]: pet[5] for pet in pets}

        def read_roster(client, expected_species, selected_guid, hunger=None):
            fields = self.take(client, 12852, repeated=True)
            records = [dict(scalar_fields(value)) for tag, value in fields if tag == 1]
            self.assertEqual({record[1] for record in records}, set(expected_species))
            self.assertEqual(dict(fields)[2], selected_guid)
            if hunger is not None:
                self.assertEqual({record[1]: record[2] for record in records}, hunger)
            return {record[1]: record[5] for record in records}

        def summon(client, species, name):
            client.send(10990, integer(1, 1))
            packets = dict(self.replies(client))
            outer = dict(scalar_fields(packets[11851]))
            pet = dict(scalar_fields(outer[1]))
            self.assertEqual((pet[2], pet[7]), (species, name.encode()))
            self.assertEqual(dict(scalar_fields(packets[11872])), {1: 1, 2: pet[1]})
            return pet[1]

        def recall(client, object_id):
            client.send(10990, integer(1, 0))
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[10528])), {1: object_id})
            self.assertEqual(dict(scalar_fields(packets[11872])), {1: 0, 2: object_id})

        def enter_world(web, token, role):
            manifest = fixture.request(web.server_port, "GET", "/bootstrap")[1]
            status, state = fixture.request(
                web.server_port,
                "POST",
                "/world/enter",
                token,
                {
                    "character_id": role,
                    "locale": "EN",
                    "resource_revision": manifest["resource_revision"],
                },
            )
            self.assertEqual(status, 200, state)

        with patch.dict(CONTENT, {"practice_pet_skill_books": book_profile}):
            with serve() as (web, game):
                http_token, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, "TwoPetCaretaker")
                    self.assertEqual(role, 1)
                    self.read_scene(client, role, class_id=first_scene, config=config)
                    self.assertEqual(self.take(client, 12852), {2: 0, 3: 1})
                    client.send(10276, integer(1, 1))
                    self.assertEqual([message for message, _ in self.replies(client)].count(10870), 1)
                    capture(client, first_target, first_pet, 1)

                    client.send(10449)
                    self.read_scene(client, role, class_id=second_scene, include_config=False)
                    read_roster(client, (first_pet,), 0)
                    client.send(10276, integer(1, 1))
                    self.assertEqual([message for message, _ in self.replies(client)].count(10870), 2)
                    guids = capture(client, second_target, second_pet, 2)
                    second_guid = guids[second_pet]

                    client.send(11257, integer(1, mission_id))
                    self.assert_mission_entry(self.take(client, 10482)[1], mission_id, 1)
                    client.send(12040, integer(1, mission_id) + integer(2, 0) + integer(3, 2))
                    self.assertEqual(self.take(client, 11827), {1: mission_id, 2: 0, 3: 2})
                    client.send(12895, integer(1, mission_id))
                    self.assertEqual(self.take(client, 12550), {1: mission_id, 2: 1})
                    self.take(client, 10408)
                    self.take(client, 10408)

                    client.send(13022, integer(1, guids[first_pet]))
                    self.assertEqual(self.take(client, 12044), {1: guids[first_pet]})
                    enter_world(web, http_token, role)
                    skill = {
                        "character_id": role,
                        "request_id": "learn-copperwing",
                        "action": "learn_companion_skill",
                        "target": str(book_id),
                    }
                    status, learned = fixture.request(web.server_port, "POST", "/world/action", http_token, skill)
                    self.assertEqual(status, 200, learned)
                    self.assertEqual(learned["practice_pet"]["skill"], {"id": "copperwing-sense", "slot": "forage"})
                    self.assertEqual([message for message, _ in self.replies(client)], [10408])
                    client.send(12911, integer(1, guids[first_pet]) + integer(2, food_group) + integer(3, food_id))
                    meal = self.replies(client)
                    self.assertEqual([message for message, _ in meal], [10408, 12494, 11065])
                    self.assertEqual(dict(scalar_fields(meal[1][1])), {1: guids[first_pet], 2: 25})
                    self.assertEqual(dict(scalar_fields(meal[2][1])), {1: guids[first_pet], 2: food_id})
                    pet_object = summon(client, first_pet, "Copperwing")
                    recall(client, pet_object)
                    client.send(13022, integer(1, second_guid))
                    self.assertEqual(self.take(client, 12044), {1: second_guid})
                    second_object = summon(client, second_pet, "Mossfin")
                    recall(client, second_object)

            with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, class_id=second_scene, config=config)
                restored = read_roster(client, (first_pet, second_pet), second_guid, {first_pet: 25, second_pet: 0})
                self.assertEqual(restored, guids)
                client.send(10276, integer(1, 1))
                self.assertEqual([message for message, _ in self.replies(client)].count(10870), 2)
                pet_object = summon(client, second_pet, "Mossfin")
                recall(client, pet_object)
                client.send(13022, integer(1, guids[first_pet]))
                self.assertEqual(self.take(client, 12044), {1: guids[first_pet]})
                summon(client, first_pet, "Copperwing")
                http_token, _ = self.ticket(web, TEST_KEY)
                enter_world(web, http_token, role)
                state = fixture.request(web.server_port, "GET", "/world/state", http_token)[1]
                self.assertEqual(state["practice_pet"]["skill"], {"id": "copperwing-sense", "slot": "forage"})


if __name__ == "__main__":
    unittest.main()
