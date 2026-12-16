"""Verify Quick Deposit categories and inventory moves over the local TCP protocol."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_depot import DepotProfile, load_depot
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import item_message, load_bag
from pwm.protocol.global_wire import integer, scalar_fields


class QuickDepotTcpTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_selected_category_survives_restart_and_deposits_only_its_items(self):
        """Restore the category on login and deposit once across repeated requests."""
        selected_item, other_item = 11002, 6000
        banker = SceneNpc(2000710, 3419, (188.43, 300.04, 182.04), 10, 1)
        scene = Scene(6, (186.93, 300.01, 182.04), npcs=(banker,))
        bag = {
            "slots": 2,
            "items": {str(item): {"max_stack": 99, "bound": True} for item in (selected_item, other_item)},
        }
        depot = DepotProfile(
            2,
            frozenset({selected_item, other_item}),
            {3419: 2},
            {1: 1, 2: 1},
            {selected_item: 2},
            frozenset({selected_item}),
        )
        factory = partial(GlobalGameServer, depot=depot)

        def acknowledge(client, backpack):
            """Read the scene inventory snapshot up to its category flags."""
            client.send(10276, integer(1, 1))
            self.assertEqual(dict(scalar_fields(self.take(client, 10870)[1]))[1], banker.server_id)
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 0})
            for slot, stack in backpack.items():
                self.assertEqual(self.take_body(client, 10408), item_message(slot, stack))
            self.assertEqual(self.take(client, 11606), {1: 0, 2: 2, 3: 3})
            return self.take(client, 11057, repeated=True)

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuickDepot")
                self.read_scene(client, role, class_id=scene.class_id)
                self.assertEqual(acknowledge(client, {}), [(1, 0), (2, 0), (2, 0), (2, 0)])
                client.send(11579, example_body(11579, "enable_group_two"))
                self.assertEqual(self.take(client, 11057, repeated=True), [(1, 0), (2, 0), (2, 0), (2, 1)])
                self.assertTrue(game.grant_item("local", role, other_item, 4))
                self.assertTrue(game.grant_item("local", role, selected_item, 3))
                with closing(web.connect()) as database:
                    backpack = load_bag(database, role)
                for slot, stack in backpack.items():
                    self.assertEqual(self.take_body(client, 10408), item_message(slot, stack))
                self.flush_commands(client)

        with self.serve(scene, bag=bag, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, class_id=scene.class_id)
                self.assertEqual(acknowledge(client, backpack), [(1, 0), (2, 0), (2, 0), (2, 1)])

                client.send(11541, example_body(11541, "quick_deposit_button"))
                self.assertEqual(self.take_body(client, 10408), item_message(1, None))
                self.assertEqual(self.take_body(client, 10408), item_message(0, backpack[1], pack_type=3))
                client.send(11541, example_body(11541, "quick_deposit_button"))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    self.assertEqual(load_bag(database, role), {0: backpack[0]})
                    self.assertEqual(load_depot(database, role), {0: backpack[1]})

                client.send(11579, example_body(11579, "disable_group_two"))
                self.assertEqual(self.take(client, 11057, repeated=True), [(1, 0), (2, 0), (2, 0), (2, 0)])
                self.assertTrue(game.grant_item("local", role, selected_item, 1))
                with closing(web.connect()) as database:
                    fresh = load_bag(database, role)[1]
                self.assertNotEqual(fresh.guid, backpack[1].guid)
                self.assertEqual(self.take_body(client, 10408), item_message(1, fresh))
                client.send(11541, example_body(11541, "quick_deposit_button"))
                self.flush_commands(client)
                client.send(11579, example_body(11579, "enable_same_item"))
                self.assertEqual(self.take(client, 11057, repeated=True), [(1, 1), (2, 0), (2, 0), (2, 0)])
                client.send(11541, example_body(11541, "quick_deposit_button"))
                self.assertEqual(self.take_body(client, 10408), item_message(1, None))
                self.assertEqual(self.take_body(client, 10408), item_message(1, fresh, pack_type=3))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    self.assertEqual(load_bag(database, role), {0: backpack[0]})
                    self.assertEqual(load_depot(database, role), {0: backpack[1], 1: fresh})
