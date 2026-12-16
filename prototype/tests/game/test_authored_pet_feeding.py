"""Verify an authored pet meal over the local TCP service."""

import json
import sqlite3
import unittest
from contextlib import closing
from functools import partial

import test_global_game as game_tests

from pwm.game.global_game import GlobalGameServer, load_scene
from pwm.game.global_inventory import load_bag
from pwm.protocol.global_wire import integer, scalar_fields

SCENE = 739230
FOOD = 739231
GROUP = 72
PET = 739232
TARGET = 227392
SPAWN = [4.0, 3.0, 12.0]
BAG = {"slots": 2, "items": {str(FOOD): {"max_stack": 3, "bound": True}}}


class AuthoredPetFeedingTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take

    def replies(self, client):
        """Return the messages queued before a heartbeat response.

        Args:
            client: Authenticated loopback test client.

        Returns:
            Ordered application messages.
        """
        client.send(1)
        messages = []
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)
            else:
                messages.append(packet)
        return messages

    def select(self, client, role):
        """Enter a saved role up to its scene acknowledgement.

        Args:
            client: Authenticated loopback client for the selected role.
            role: Saved role GUID.

        Returns:
            The saved pet roster from this entry.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.take(client, 12035)
        self.assertEqual(self.take(client, 10954)[1], SCENE)
        self.take(client, 12507)
        return self.take(client, 12852)

    def quantity(self, game, role):
        """Return the amount of authored food in the role's regular backpack.

        Args:
            game: Open local game service.
            role: Role whose meal supply is being checked.

        Returns:
            Total quantity of the configured food item.
        """
        with closing(game.world.connect()) as database:
            return sum(stack.quantity for stack in load_bag(database, role).values() if stack.item_id == FOOD)

    def assert_meal(self, messages, guid, hunger):
        """Verify the committed stack update, satiety, and feed notification.

        Args:
            messages: Ordered packets from the feed operation.
            guid: Saved pet GUID.
            hunger: Expected updated satiety value.
        """
        self.assertEqual([message for message, _ in messages], [10408, 12494, 11065])
        self.assertEqual(dict(scalar_fields(messages[1][1])), {1: guid, 2: hunger})
        self.assertEqual(dict(scalar_fields(messages[2][1])), {1: guid, 2: FOOD})

    def test_feeding_spends_one_owned_item_and_restores_satiety(self):
        """Migrate an existing pet, reject invalid meals, and persist the capped value."""
        profile = self.directory / "meadow-scene.json"
        profile.write_text(
            json.dumps(
                {
                    "class_id": SCENE,
                    "spawn": SPAWN,
                    "npcs": [{"server_id": TARGET, "data_id": PET + 1, "position": SPAWN, "level": 1, "force": 0}],
                    "practice_pet": {
                        "role_id": 1,
                        "data_id": PET,
                        "name": "Orchid Skipper",
                        "tame_target_id": TARGET,
                        "food": {"group_id": GROUP, "item_id": FOOD, "increase": 11, "max_hunger": 19},
                    },
                }
            ),
            encoding="utf-8",
        )
        factory = partial(GlobalGameServer, scene_players=True)
        scene = load_scene(profile)
        serve = partial(self.serve, scene, bag=BAG, game_factory=factory)
        with serve() as (_, game):
            owner = game.create_role("local", "MeadowMapper", {2: 0, 3: 1}, ())["id"]
            visitor = game.create_role("second", "LinenWanderer", {2: 0, 3: 1}, ())["id"]
            self.assertEqual(owner, 1)
            self.assertTrue(game.grant_practice_tame("local", scene.practice_pet))
            self.assertTrue(game.grant_item("local", owner, FOOD, 1))
            self.assertTrue(game.grant_item("second", visitor, FOOD, 1))
        with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
            columns = {row[1] for row in database.execute("PRAGMA table_info(global_practice_tames)")}
            if "hunger" in columns:
                database.execute("ALTER TABLE global_practice_tames DROP COLUMN hunger")

        meal = integer(1, owner) + integer(2, GROUP) + integer(3, FOOD)
        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.assertEqual(self.select(client, visitor), {2: 0, 3: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(12911, meal)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.quantity(game, visitor), 1)

            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                pet = dict(scalar_fields(self.select(client, owner)[1]))
                self.assertEqual((pet[1], pet[2], pet[5]), (PET, 0, owner))
                self.replies(client)
                client.send(12911, meal)
                self.assertEqual(self.replies(client), [])
                client.send(10276, integer(1, 1))
                self.replies(client)
                for request in (
                    meal + integer(3, FOOD),
                    meal[:-1],
                    integer(1, owner + 1) + integer(2, GROUP) + integer(3, FOOD),
                    integer(1, owner) + integer(2, GROUP + 1) + integer(3, FOOD),
                    integer(1, owner) + integer(2, GROUP) + integer(3, FOOD + 1),
                ):
                    with self.subTest(payload=request.hex()):
                        client.send(12911, request)
                        self.assertEqual(self.replies(client), [])
                self.assertEqual(self.quantity(game, owner), 1)

                client.send(12911, meal)
                self.assert_meal(self.replies(client), owner, 11)
                self.assertEqual(self.quantity(game, owner), 0)
                client.send(12911, meal)
                self.assertEqual(self.replies(client), [])

                self.assertTrue(game.grant_item("local", owner, FOOD, 2))
                self.take(client, 10408)
                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_meal BEFORE UPDATE OF hunger ON global_practice_tames
                        BEGIN
                            SELECT RAISE(ABORT, 'fixture interrupted meal');
                        END
                    """)
                client.send(12911, meal)
                self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(self.quantity(game, owner), 2)
                with closing(game.world.connect()) as database:
                    database.execute("DROP TRIGGER reject_meal")

            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                saved = dict(scalar_fields(self.select(client, owner)[1]))
                self.assertEqual(saved, pet | {2: 11})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(12911, meal)
                self.assert_meal(self.replies(client), owner, 19)
                client.send(12911, meal)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.quantity(game, owner), 1)

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                saved = dict(scalar_fields(self.select(client, owner)[1]))
                self.assertEqual(saved, pet | {2: 19})
                client.send(10276, integer(1, 1))
                self.replies(client)
                self.assertEqual(self.quantity(game, owner), 1)
