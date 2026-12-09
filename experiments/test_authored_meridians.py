"""Verify linked meridian activation in an authored local profile."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene
from global_wire import integer, scalar_fields
import test_global_game as game_tests


MANUAL = 731087
MATERIAL = 731088
ROOT = 4
CHILD = 9
MIN_LEVEL = 7
PROFILE = {
    "manual_id": MANUAL,
    "manual_level": 2,
    "min_role_level": MIN_LEVEL,
    "material_id": MATERIAL,
    "nodes": [
        {"slot_id": ROOT, "cost": 3},
        {"slot_id": CHILD, "cost": 7, "requires": ROOT},
    ],
}
BAG = {"slots": 4, "items": {str(MATERIAL): {"max_stack": 4, "bound": True}}}
EMPTY_SYNC = bytes.fromhex("080110001a6a080010001800" + "2800" * 50)
SCENE = Scene(731089, (1.0, 2.0, 3.0))


class AuthoredMeridianTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    create = game_tests.GlobalGameTest.create
    read_scene = game_tests.GlobalGameTest.read_scene

    def replies(self, client):
        """Return the messages queued before a heartbeat response.

        Args:
            client: Authenticated loopback test client.

        Returns:
            Ordered application messages sent since the prior drain.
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

    def assert_snapshot(self, messages, *active, sync_type=1, manual_level=2):
        """Check an authored manual packet and its exact slot positions.

        Args:
            messages: Ordered application messages from the operation or entry.
            *active: Slot IDs expected to have their flags set.
            sync_type: Expected initialization or update mode.
            manual_level: Expected saved level of the prepared manual.
        """
        payload, = [payload for message, payload in messages if message == 10236]
        actual_type, energy, manual = list(scalar_fields(payload))
        self.assertEqual((actual_type, energy, manual[0]), ((1, sync_type), (2, 0), 3))
        fields = list(scalar_fields(manual[1]))
        self.assertEqual(fields[:3], [(1, MANUAL), (2, manual_level), (3, 0)])
        self.assertEqual(fields[3:], [(5, int(slot in active)) for slot in range(50)])

    def set_level(self, game, role, level):
        """Set the authored level through the test's isolated database.

        Args:
            game: Open local game service.
            role: Character receiving the fixture's test level.
            level: Level to persist for the next scene entry.
        """
        with closing(game.world.connect()) as database:
            database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role))

    def balance(self, game, role):
        """Read the authored material quantity across all of the role's stacks.

        Args:
            game: Open local game service.
            role: Character whose backpack is being checked.

        Returns:
            Total material quantity in the regular backpack.
        """
        with closing(game.world.connect()) as database:
            return database.execute("""
                SELECT COALESCE(SUM(quantity), 0) FROM global_bag WHERE character_id = ? AND item_id = ?
            """, (role, MATERIAL)).fetchone()[0]

    def test_material_spend_dependency_and_reentry(self):
        """Reject early and unaffordable requests, then restore both saved nodes."""
        factory = partial(GlobalGameServer, meridians=PROFILE)
        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS,
                        game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "GlassKestrel")
                self.read_scene(client, role, class_id=SCENE.class_id)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 9))
                client.send(10276, integer(1, 1))
                self.assertIn((10236, EMPTY_SYNC), self.replies(client))
                client.send(12272, self.request(ROOT))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 9)
                self.set_level(game, role, MIN_LEVEL)

            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.enter_role(client, role)
                client.send(12272, self.request(ROOT))
                self.assertEqual(self.replies(client), [])
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                for payload in (self.request(CHILD), self.request(13), self.request(ROOT, manual=1),
                                self.request(ROOT, paid=1), self.request(ROOT, batch=1),
                                self.request(ROOT, recommended=2), self.request(ROOT) + integer(2, ROOT),
                                self.request(ROOT)[:-1]):
                    with self.subTest(payload=payload.hex()):
                        client.send(12272, payload)
                        self.assertEqual(self.replies(client), [])
                        self.assertEqual(self.balance(game, role), 9)

                client.send(12272, self.request(ROOT, recommended=1))
                updated = self.replies(client)
                self.assertEqual([message for message, _ in updated], [10408, 10236])
                self.assert_snapshot(updated, ROOT, sync_type=2)
                self.assertEqual(self.balance(game, role), 6)
                client.send(12272, self.request(CHILD))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 6)

                self.assertTrue(game.grant_item("local", role, MATERIAL, 2))
                self.replies(client)
                client.send(12272, self.request(CHILD))
                updated = self.replies(client)
                self.assertEqual([message for message, _ in updated], [10408, 10408, 10236])
                self.assert_snapshot(updated, ROOT, CHILD, sync_type=2)
                self.assertEqual(self.balance(game, role), 1)
                for slot in (ROOT, CHILD):
                    client.send(12272, self.request(slot))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 1)

        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS,
                        game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT, CHILD)
                self.assertEqual(self.balance(game, role), 1)

    def test_manual_upgrade_migrates_node_state_and_spends_material_once(self):
        """Restore an active node while applying exactly one saved manual upgrade."""
        serve = partial(self.serve, SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS)
        upgrade = integer(1, 2) + integer(2, MANUAL)
        old_factory = partial(GlobalGameServer, meridians=PROFILE)
        new_factory = partial(GlobalGameServer, meridians=PROFILE | {"upgrade_cost": 4})

        with serve(game_factory=old_factory) as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "StoneLeaf")
                self.read_scene(client, role, class_id=SCENE.class_id)
                self.set_level(game, role, MIN_LEVEL)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 8))
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                client.send(12272, self.request(ROOT))
                self.assert_snapshot(self.replies(client), ROOT, sync_type=2)
                client.send(12836, upgrade)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 5)

        with serve(game_factory=new_factory) as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT)
                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_manual BEFORE INSERT ON global_meridian_manual_ranks
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                client.send(12836, upgrade)
                self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(self.balance(game, role), 5)
                with closing(game.world.connect()) as database:
                    database.execute("DROP TRIGGER reject_manual")
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(12836, upgrade)
                self.assertEqual(self.replies(client), [])
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT)
                for invalid in (integer(1, 1) + integer(2, MANUAL), integer(1, 2) + integer(2, MANUAL + 1),
                                upgrade + integer(3, 1)):
                    client.send(12836, invalid)
                    self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 5)
                client.send(12836, upgrade)
                changed = self.replies(client)
                self.assertIn(10408, [message for message, _ in changed])
                self.assert_snapshot(changed, ROOT, sync_type=2, manual_level=3)
                self.assertEqual(self.balance(game, role), 1)
                client.send(12836, upgrade)
                self.assertEqual(self.replies(client), [])
                self.assertTrue(game.grant_item("local", role, MATERIAL, 7))
                self.replies(client)
                client.send(12272, self.request(CHILD))
                self.assert_snapshot(self.replies(client), ROOT, CHILD, sync_type=2, manual_level=3)
                self.assertEqual(self.balance(game, role), 1)

        with serve(game_factory=new_factory) as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT, CHILD, manual_level=3)
                self.assertEqual(self.balance(game, role), 1)

    def test_failed_activation_write_restores_spent_material(self):
        """Keep material and the node unchanged when its insert aborts."""
        factory = partial(GlobalGameServer, meridians=PROFILE)
        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS,
                        game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ClayKestrel")
                self.read_scene(client, role, class_id=SCENE.class_id)
                self.set_level(game, role, MIN_LEVEL)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 4))
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_meridian BEFORE INSERT ON global_meridian_nodes
                        BEGIN
                            SELECT RAISE(ABORT, 'fixture interrupted activation');
                        END
                    """)
                client.send(12272, self.request(ROOT))
                self.assertIsNone(client.receive_before_disconnect())
                self.assertEqual(self.balance(game, role), 4)

            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))

    def enter_role(self, client, role):
        """Select an existing test role and read its scene assignment.

        Args:
            client: Newly authenticated loopback client.
            role: Saved character to select.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.read_scene(client, role, level=MIN_LEVEL, class_id=SCENE.class_id)
        self.replies(client)

    @staticmethod
    def request(slot, *, manual=MANUAL, paid=0, batch=0, recommended=0):
        """Encode the five scalar fields sent by a meridian activation control.

        Args:
            slot: Requested slot ID.
            manual: Requested manual ID.
            paid: Value of the currency use flag.
            batch: Value of the batch activation flag.
            recommended: Value of the recommendation flag.

        Returns:
            Authored TCP client's activation request body.
        """
        return b"".join(integer(field, value) for field, value in
                        enumerate((manual, slot, paid, batch, recommended), 1))
