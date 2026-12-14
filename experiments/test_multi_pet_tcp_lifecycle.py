"""Exercise collection of two pets through native capture and selection routes."""

from functools import partial
import unittest

from global_game import GlobalGameServer, Scene, SceneNpc
import test_global_game as fixture
from test_global_game import TEST_KEY, integer, scalar_fields


class MultiPetTcpLifecycleTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    ticket = fixture.GlobalGameTest.ticket
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def test_two_pets_are_captured_selected_and_restored_over_tcp(self):
        first_scene, second_scene = 931101, 931102
        first_pet, second_pet = 931111, 931112
        first_target, second_target = 931121, 931122
        spawn_a, spawn_b = (0.0, 0.0, 0.0), (12.0, 0.0, 4.0)
        config = {587: 0, 682: 513, 687: 511}
        first = Scene(first_scene, spawn_a, exit_to=second_scene,
                      npcs=(SceneNpc(first_target, first_pet, spawn_a, 1, 0),),
                      practice_pet={"role_id": 1, "data_id": first_pet, "name": "Copperwing",
                                    "tame_target_id": first_target})
        second = Scene(second_scene, spawn_b, exit_to=first_scene,
                       npcs=(SceneNpc(second_target, second_pet, spawn_b, 1, 0),),
                       practice_pet={"role_id": 1, "data_id": second_pet, "name": "Mossfin",
                                     "tame_target_id": second_target})
        serve = partial(self.serve, first, extra_scenes=(second,),
                        game_factory=partial(GlobalGameServer, scene_players=True))

        def capture(client, target_id, species, count):
            client.send(12890, integer(1, 51301) + integer(2, target_id))
            roster = self.take(client, 12852, repeated=True)
            pets = [dict(scalar_fields(value)) for tag, value in roster if tag == 1]
            self.assertIn(species, {pet[1] for pet in pets})
            self.assertEqual((dict(roster)[2], dict(roster)[3]), (0, count))
            self.assertEqual(self.take(client, 10662), {1: species})
            return {pet[1]: pet[5] for pet in pets}

        def read_roster(client, expected_species, selected_guid):
            fields = self.take(client, 12852, repeated=True)
            records = [dict(scalar_fields(value)) for tag, value in fields if tag == 1]
            self.assertEqual({record[1] for record in records}, set(expected_species))
            self.assertEqual(dict(fields)[2], selected_guid)
            return {record[1]: record[5] for record in records}

        with serve() as (web, game):
            with self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "TwoPetCaretaker")
                self.assertEqual(role, 1)
                self.read_scene(client, role, class_id=first_scene, config=config)
                self.assertEqual(self.take(client, 12852), {2: 0, 3: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                capture(client, first_target, first_pet, 1)

                client.send(10449)
                self.read_scene(client, role, class_id=second_scene, include_config=False)
                read_roster(client, (first_pet,), 0)
                client.send(10276, integer(1, 1))
                self.take(client, 10870)
                guids = capture(client, second_target, second_pet, 2)
                second_guid = guids[second_pet]

                client.send(13022, integer(1, second_guid))
                self.assertEqual(self.take(client, 12044), {1: second_guid})
                client.send(10990, integer(1, 1))
                summoned = dict(scalar_fields(self.take(client, 11851)[1]))
                self.assertEqual((summoned[2], summoned[7]), (second_pet, b"Mossfin"))
                self.assertEqual(self.take(client, 11872), {1: 1, 2: summoned[1]})
                client.send(10990, integer(1, 0))
                self.assertEqual(self.take(client, 10528), {1: summoned[1]})
                self.assertEqual(self.take(client, 11872), {1: 0, 2: summoned[1]})

        with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, class_id=second_scene, config=config)
            guids = read_roster(client, (first_pet, second_pet), second_guid)
            self.assertEqual(guids[second_pet], second_guid)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            client.send(10990, integer(1, 1))
            summoned = dict(scalar_fields(self.take(client, 11851)[1]))
            self.assertEqual((summoned[2], summoned[7]), (second_pet, b"Mossfin"))
            self.assertEqual(self.take(client, 11872), {1: 1, 2: summoned[1]})


if __name__ == "__main__":
    unittest.main()
