"""Verify linked meridian activation in an authored local profile."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as game_tests

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.protocol.global_wire import integer, scalar_fields

MANUAL = 1
MATERIAL = 9531
LEARN_MATERIAL = 9550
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
MERIDIAN_CONFIG = {587: 0, 1824: 1, 2185: 1, 2186: 1}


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
        (payload,) = [payload for message, payload in messages if message == 10236]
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

    def balance(self, game, role, item=MATERIAL):
        """Read the authored material quantity across all of the role's stacks.

        Args:
            game: Open local game service.
            role: Character whose backpack is being checked.
            item: Material whose balance is expected.

        Returns:
            Total material quantity in the regular backpack.
        """
        with closing(game.world.connect()) as database:
            return database.execute(
                """
                SELECT COALESCE(SUM(quantity), 0) FROM global_bag WHERE character_id = ? AND item_id = ?
            """,
                (role, item),
            ).fetchone()[0]

    def test_native_meridian_config_is_scoped_to_the_authored_profile(self):
        for profile in (None, PROFILE | {"min_role_level": 179}):
            with self.subTest(enabled=profile is not None):
                factory = partial(GlobalGameServer, meridians=profile)
                with (
                    self.serve(SCENE, bag=BAG, game_factory=factory) as (web, game),
                    self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client,
                ):
                    self.take(client, 10003)
                    role = self.create(client, "MeridianGateOn" if profile is not None else "MeridianGateOff")
                    config = MERIDIAN_CONFIG if profile is not None else {587: 0}
                    self.read_scene(client, role, class_id=SCENE.class_id, config=config)

    def test_crimson_book_node_five_accepts_one_connected_node(self):
        """Activate Crimson Book node 5 through its level-one JD connections."""
        profile = PROFILE | {
            "manual_level": 1,
            "min_role_level": 179,
            "nodes": [
                {"slot_id": 1, "cost": 6},
                {"slot_id": 2, "cost": 6, "requires": 1},
                {"slot_id": 3, "cost": 7, "requires": 1},
                {"slot_id": 5, "cost": 12, "requires_any": [1, 2, 3]},
            ],
        }
        bag = {"slots": 4, "items": {str(MATERIAL): {"max_stack": 99, "bound": True}}}
        factory = partial(GlobalGameServer, meridians=profile)
        with self.serve(SCENE, bag=bag, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
            role = game.create_role("local", "CrimsonLink", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.set_level(game, role, 179)
            self.assertTrue(game.grant_item("local", role, MATERIAL, 18))
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role, level=179)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), manual_level=1)
                client.send(12272, self.request(5))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 18)
                client.send(12272, self.request(1))
                self.assert_snapshot(self.replies(client), 1, sync_type=2, manual_level=1)
                self.assertEqual(self.balance(game, role), 12)
                client.send(12272, self.request(5))
                self.assert_snapshot(self.replies(client), 1, 5, sync_type=2, manual_level=1)
                client.send(12272, self.request(5))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 0)
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role, level=179)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), 1, 5, manual_level=1)
                self.assertEqual(self.balance(game, role), 0)

    def test_crimson_book_node_five_publishes_saved_critical_rating(self):
        """Earn the manual, learn it and keep the critical rating after restart."""
        profile = PROFILE | {
            "manual_level": 1,
            "min_role_level": 179,
            "learn_material_id": LEARN_MATERIAL,
            "nodes": [
                {"slot_id": 1, "cost": 6},
                {"slot_id": 5, "cost": 12, "requires": 1, "critical_bonus": 59},
            ],
        }
        bag = {
            "slots": 4,
            "items": {str(item): {"max_stack": 99, "bound": True} for item in (MATERIAL, LEARN_MATERIAL)},
        }
        quest = {
            "mission_id": 7501,
            "scene_class": SCENE.class_id,
            "npc": {"data_id": 8501, "position": list(SCENE.spawn), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": LEARN_MATERIAL, "quantity": 1}, {"item_id": MATERIAL, "quantity": 18}],
        }
        mission = integer(1, quest["mission_id"])
        learn = integer(1, 1) + integer(2, MANUAL)
        factory = partial(GlobalGameServer, meridians=profile)
        serve = partial(
            self.serve,
            SCENE,
            bag=bag,
            quest=quest,
            starting_stats=game_tests.EARLY_CONQUEST_STARTING_STATS,
            game_factory=factory,
        )

        def verify_critical(client, tag, expected):
            client.send(12356)
            attributes = dict(scalar_fields(self.take(client, 10333)[1]))
            self.assertEqual(
                {key: value for key, value in attributes.items() if key in (21, 23, 41, 71, 73)},
                {tag: expected} if expected else {},
            )

        with serve() as (web, game):
            roles = {}
            for profession, tag in ((4, 21), (1, 71)):
                role = game.create_role(
                    "local", f"CrimsonCrit{profession}", {2: 0, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131]
                )["id"]
                roles[tag] = role
                self.set_level(game, role, 179)
                with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                    self.enter_role(client, role, level=179)
                    client.send(10276, integer(1, 1))
                    self.assertIn((10236, EMPTY_SYNC), self.replies(client))
                    client.send(12836, learn)
                    self.assertEqual(self.replies(client), [])
                    client.send(11257, mission)
                    self.assertEqual(self.take(client, 10482)[2], 1)
                    self.assertEqual(self.take(client, 11827)[3], 1)
                    self.assertEqual(self.take(client, 11827)[3], 2)
                    client.send(12895, mission)
                    self.assertEqual(self.take(client, 12550)[2], 1)
                    self.replies(client)
                    self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 1)
                    self.assertEqual(self.balance(game, role), 18)
                    client.send(12836, learn)
                    messages = self.replies(client)
                    self.assert_snapshot(messages, sync_type=2, manual_level=1)
                    self.assertIn((11963, integer(1, 1)), messages)
                    self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 0)
                    verify_critical(client, tag, 0)
                    client.send(12272, self.request(1))
                    self.assert_snapshot(self.replies(client), 1, sync_type=2, manual_level=1)
                    verify_critical(client, tag, 0)
                    client.send(12272, self.request(5))
                    self.assert_snapshot(self.replies(client), 1, 5, sync_type=2, manual_level=1)
                    verify_critical(client, tag, 59)
                    client.send(12272, self.request(5))
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(self.balance(game, role), 0)
                    verify_critical(client, tag, 59)

        with serve() as (web, game):
            for tag, role in roles.items():
                with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                    self.enter_role(client, role, level=179)
                    client.send(10276, integer(1, 1))
                    self.assert_snapshot(self.replies(client), 1, 5, manual_level=1)
                    client.send(12895, mission)
                    self.assertEqual(self.take(client, 12550)[2], 0)
                    client.send(12836, learn)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 0)
                    self.assertEqual(self.balance(game, role), 0)
                    verify_critical(client, tag, 59)

    def test_material_spend_dependency_and_reentry(self):
        """Reject early and unaffordable requests, then restore both saved nodes."""
        factory = partial(GlobalGameServer, meridians=PROFILE)
        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "GlassKestrel")
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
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
                for payload in (
                    self.request(CHILD),
                    self.request(13),
                    self.request(ROOT, manual=MANUAL + 1),
                    self.request(ROOT, paid=1),
                    self.request(ROOT, batch=1),
                    self.request(ROOT, recommended=2),
                    self.request(ROOT) + integer(2, ROOT),
                    self.request(ROOT)[:-1],
                ):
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

        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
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
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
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
                for invalid in (
                    integer(1, 1) + integer(2, MANUAL),
                    integer(1, 2) + integer(2, MANUAL + 1),
                    upgrade + integer(3, 1),
                ):
                    client.send(12836, invalid)
                    self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 5)
                client.send(12836, upgrade)
                changed = self.replies(client)
                self.assertEqual([message for message, _ in changed], [10408, 10408, 10236, 11963])
                self.assert_snapshot(changed, ROOT, sync_type=2, manual_level=3)
                self.assertEqual(changed[-1][1], integer(1, 2))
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

    def test_manual_can_be_learned_once_before_meridian_nodes_can_activate(self):
        """Spend the distinct teaching material and resume the learned manual after restart."""
        bag = BAG | {"items": BAG["items"] | {str(LEARN_MATERIAL): {"max_stack": 4, "bound": True}}}
        profile = PROFILE | {"manual_level": 1, "learn_material_id": LEARN_MATERIAL, "upgrade_cost": 2}
        serve = partial(
            self.serve,
            SCENE,
            bag=bag,
            starting_stats=game_tests.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, meridians=profile),
        )
        learn = integer(1, 1) + integer(2, MANUAL)
        upgrade = integer(1, 2) + integer(2, MANUAL)
        with serve() as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "Copper Tern")
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
                self.set_level(game, role, MIN_LEVEL)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 5))
                client.send(10276, integer(1, 1))
                self.assertIn((10236, EMPTY_SYNC), self.replies(client))
                for message, payload in ((12836, learn), (12836, upgrade), (12272, self.request(ROOT))):
                    client.send(message, payload)
                    self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role), 5)
                self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 0)
                self.assertTrue(game.grant_item("local", role, LEARN_MATERIAL, 2))
                self.replies(client)
                for invalid in (
                    learn[:-1],
                    learn + integer(1, 1),
                    learn + integer(3, 1),
                    integer(1, 1) + integer(2, MANUAL + 1),
                ):
                    client.send(12836, invalid)
                    self.assertEqual(self.replies(client), [])
                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_manual_learning BEFORE INSERT ON global_meridian_manual_learned
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                    client.send(12836, learn)
                    self.assertIsNone(client.receive_before_disconnect())
                    self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 2)
                    self.assertEqual(
                        database.execute("SELECT COUNT(*) FROM global_meridian_manual_learned").fetchone()[0], 0
                    )
                    database.execute("DROP TRIGGER reject_manual_learning")

            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assertIn((10236, EMPTY_SYNC), self.replies(client))
                client.send(12836, learn)
                client.send(1)
                self.take(client, 10408)
                self.assert_snapshot([(10236, self.take_body(client, 10236))], sync_type=2, manual_level=1)
                self.assertEqual(self.take(client, 11963), {1: 1})
                self.assertEqual(self.take(client, 2), {})
                client.send(12836, learn)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 1)
                self.assertEqual(self.balance(game, role), 5)

        with serve() as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), manual_level=1)
                client.send(12272, self.request(ROOT))
                self.assert_snapshot(self.replies(client), ROOT, sync_type=2, manual_level=1)
                client.send(12836, upgrade)
                self.assert_snapshot(self.replies(client), ROOT, sync_type=2, manual_level=2)
                self.assertEqual(self.balance(game, role), 0)
                self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 1)

    def test_existing_active_meridian_can_opt_in_without_relearning(self):
        """Restore a previously used manual without charging a new teaching material."""
        bag = BAG | {"items": BAG["items"] | {str(LEARN_MATERIAL): {"max_stack": 4, "bound": True}}}
        profile = PROFILE | {"manual_level": 1}
        serve = partial(self.serve, SCENE, bag=bag, starting_stats=game_tests.LAB_STARTING_STATS)
        with serve(game_factory=partial(GlobalGameServer, meridians=profile)) as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "River Silhouette")
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
                self.set_level(game, role, MIN_LEVEL)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 3))
                self.assertTrue(game.grant_item("local", role, LEARN_MATERIAL, 1))
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), manual_level=1)
                client.send(12272, self.request(ROOT))
                self.assert_snapshot(self.replies(client), ROOT, sync_type=2, manual_level=1)

        opted_in = profile | {"learn_material_id": LEARN_MATERIAL}
        with serve(game_factory=partial(GlobalGameServer, meridians=opted_in)) as (web, game):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT, manual_level=1)
                client.send(12836, integer(1, 1) + integer(2, MANUAL))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(self.balance(game, role, LEARN_MATERIAL), 1)

    def test_failed_activation_write_restores_spent_material(self):
        """Keep material and the node unchanged when its insert aborts."""
        factory = partial(GlobalGameServer, meridians=PROFILE)
        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ClayKestrel")
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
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

    def test_active_node_luck_bonus_is_role_scoped_and_restored_after_restart(self):
        """Apply an opted-in node bonus only to its activated role."""
        profile = PROFILE | {
            "nodes": [
                {"slot_id": ROOT, "cost": 3, "luck_bonus": 13},
                {"slot_id": CHILD, "cost": 7, "requires": ROOT},
            ]
        }
        factory = partial(GlobalGameServer, meridians=profile)

        def verify_luck(client, expected):
            """Read the selected character's displayed luck.

            Args:
                client: Authenticated TCP connection with a selected role.
                expected: The expected effective luck.
            """
            client.send(12356)
            attributes = dict(scalar_fields(self.take(client, 10333)[1]))
            self.assertEqual(attributes.get(104), expected)

        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "MeridianLuck")
                self.read_scene(client, role, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
                self.set_level(game, role, MIN_LEVEL)
                with closing(game.world.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET luck = 4 WHERE character_id = ?", (role,))
                self.assertTrue(game.grant_item("local", role, MATERIAL, 3))
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                verify_luck(client, 4)
                client.send(12272, self.request(ROOT))
                self.assert_snapshot(self.replies(client), ROOT, sync_type=2)
                verify_luck(client, 17)

                sibling = self.create(client, "MeridianLuckSibling")
                self.read_scene(client, sibling, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
                self.set_level(game, sibling, MIN_LEVEL)
                with closing(game.world.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET luck = 4 WHERE character_id = ?", (sibling,))
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                verify_luck(client, 4)

        with self.serve(SCENE, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ):
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, role)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client), ROOT)
                verify_luck(client, 17)

            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter_role(client, sibling)
                client.send(10276, integer(1, 1))
                self.assert_snapshot(self.replies(client))
                verify_luck(client, 4)

    def enter_role(self, client, role, *, level=MIN_LEVEL):
        """Select an existing test role and read its scene assignment.

        Args:
            client: Newly authenticated loopback client.
            role: Saved character to select.
            level: Expected saved level in the scene assignment.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.read_scene(client, role, level=level, class_id=SCENE.class_id, config=MERIDIAN_CONFIG)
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
        return b"".join(
            integer(field, value) for field, value in enumerate((manual, slot, paid, batch, recommended), 1)
        )
