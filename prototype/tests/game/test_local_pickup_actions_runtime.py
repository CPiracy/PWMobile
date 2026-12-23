"""Verify the explicit local action needs the original timed collection."""

import unittest

import test_global_game as fixture
import test_mission_pickups as pickup_fixture
from protocol.fixture_fields import integer
from test_mission_pickups import CITY, HIDDEN, NEXT, OBJECTS, POINTS, PRIOR, RECIPIENT, SPAWN, flat_scene, profiles

from pwm.db import missions as mission_store
from pwm.game.global_missions import ACCEPTED, COMPLETED


class LocalPickupActionTest(unittest.TestCase):
    """Require the action-backed receipt before an ordinary mission is accepted."""

    setUp = pickup_fixture.MissionPickupTest.setUp
    serve = pickup_fixture.MissionPickupTest.serve
    ticket = pickup_fixture.MissionPickupTest.ticket
    connect = pickup_fixture.MissionPickupTest.connect
    take_body = pickup_fixture.MissionPickupTest.take_body
    take = pickup_fixture.MissionPickupTest.take
    create = pickup_fixture.MissionPickupTest.create
    read_scene = pickup_fixture.MissionPickupTest.read_scene
    assert_mission_entry = pickup_fixture.MissionPickupTest.assert_mission_entry
    reply = pickup_fixture.MissionPickupTest.reply
    barrier = pickup_fixture.MissionPickupTest.barrier
    assignment = pickup_fixture.MissionPickupTest.assignment
    send_pickup = pickup_fixture.MissionPickupTest.send_pickup
    send_move = pickup_fixture.MissionPickupTest.send_move

    def test_explicit_action_cannot_credit_an_early_or_duplicate_pickup(self):
        """Use the verified action ID and the existing stationary two-second proof."""
        quests = profiles(False)
        prerequisite = quests[-1]["pickup_prerequisite"]
        for target in prerequisite["targets"]:
            for obj in target["objects"]:
                obj["local_action_id"] = 20
        now = [1000.0]
        with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            web.clock = lambda: now[0]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "ActionGather")
                self.assignment(client, role, CITY)
                self.send_move(client, SPAWN)
                client.send(11257, integer(1, PRIOR))
                self.reply(client, 10482)
                client.send(12895, integer(1, PRIOR))
                self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                self.send_move(client, POINTS[0])
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                with web.transaction() as database:
                    self.assertEqual(mission_store.pickup_receipts(database, role, HIDDEN), {})
                now[0] += 1
                self.send_pickup(client, 0, COMPLETED)
                self.send_pickup(client, 0, ACCEPTED)
                now[0] += 2
                self.send_pickup(client, 0, COMPLETED)
                pickup = game.missions[NEXT].pickup_prerequisite
                with web.transaction() as database:
                    self.assertEqual(
                        mission_store.pickup_receipts(database, role, HIDDEN),
                        {OBJECTS[0]: pickup.definition(0, pickup.targets[0].objects[0])},
                    )
                    self.assertFalse(pickup.met(database, role))

                self.send_move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482), {2: 0})
                for index in (1, 2):
                    self.send_move(client, POINTS[index])
                    self.send_pickup(client, index, ACCEPTED)
                    now[0] += 2
                    self.send_pickup(client, index, COMPLETED)
                self.send_move(client, RECIPIENT)
                client.send(11257, integer(1, NEXT))
                self.assertEqual(self.reply(client, 10482)[2], 1)
                with web.transaction() as database:
                    self.assertEqual(pickup.collected(database, role), set(OBJECTS))
                    self.assertTrue(pickup.met(database, role))
                    self.assertIsNone(mission_store.mission_stage(database, role, HIDDEN))
                    self.assertEqual(mission_store.mission_stage(database, role, NEXT), COMPLETED)
