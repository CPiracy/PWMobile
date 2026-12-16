"""Verify Star Shift proposal and confirmation over the local Global listener."""

import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_constellation as constellation

from pwm.game.global_game import GameHandler, GlobalGameServer
from pwm.protocol.global_wire import integer

FIRST, SECOND = constellation.FIRST, constellation.SECOND
ORIGINAL = {"element_id": 871001, "element_value": 7, "base_id": 871002, "base_value": 19}
REPLACEMENT = {"element_id": 871003, "element_value": 13, "base_id": 871004, "base_value": 23}
PROFILE = constellation.PROFILE | {
    "minimum_level": 1,
    "star_shift": {"slot_id": FIRST, "initial": ORIGINAL, "replacement": REPLACEMENT},
}
COSTED_PROFILE = PROFILE | {
    "star_shift": PROFILE["star_shift"]
    | {
        "material": {
            "item_id": constellation.CHIP,
            "quantity": 2,
        }
    }
}
FIRST_SLOT, SECOND_SLOT = integer(1, FIRST), integer(1, SECOND)
PREVIEW = {1: FIRST, 2: 871003, 3: 871004}


class GlobalStarShiftTest(unittest.TestCase):
    """Run Star Shift with authored properties and disposable character state."""

    fixture = constellation.GlobalConstellationTest
    setUp = fixture.setUp
    serve = fixture.serve
    ticket = fixture.ticket
    connect = fixture.connect
    take_body = fixture.take_body
    take = fixture.take
    create = fixture.create
    read_scene = fixture.read_scene
    flush_commands = fixture.flush_commands
    slots = fixture.slots

    def assert_current(self, client, properties, ranks):
        """Check the committed attributes and rank independently of any proposal.

        Args:
            client: Active client receiving a committed planet snapshot.
            properties: Expected element and base property identifiers and values.
            ranks: Expected ranks of the first and second slot.
        """
        first = {
            1: FIRST,
            2: ranks[0],
            3: 1,
            4: properties["element_id"],
            5: properties["element_value"],
            6: properties["base_id"],
            7: properties["base_value"],
        }
        second = {1: SECOND, 2: ranks[1], 3: int(bool(ranks[0]))}
        self.assertEqual(self.slots(client), [first, second])

    def acknowledge(self, client, items, properties, ranks):
        """Acknowledge the scene and verify the Bag and loaded planet state.

        Args:
            client: Active connection that has received its scene assignment.
            items: Number of occupied Bag slots expected at entry.
            properties: Expected element and base property identifiers and values.
            ranks: Expected ranks of the first and second slot.
        """
        client.send(10276, integer(1, 1))
        self.take(client, 11606)
        for _ in range(items):
            self.take(client, 10408)
        self.assert_current(client, properties, ranks)
        self.take(client, 12432)

    def select(self, client, role):
        """Select an owned role and receive its new scene assignment.

        Args:
            client: Authenticated TCP connection.
            role: Character ID of the returning owner.
        """
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.read_scene(client, role, config={587: 0, 1463: 1})

    def test_game_config_advertises_planet_only_with_constellation_profile(self):
        """Advertise the planet switch only when the server has a profile."""
        for profile, name, expected in ((None, "NoPlanet", []), (PROFILE, "LanternConfig", [(1463, 1)])):
            with self.subTest(configured=profile is not None):
                factory = partial(GlobalGameServer, constellation=profile)
                with self.serve(bag=constellation.BAG, game_factory=factory) as (web, game):
                    _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
                    with self.connect(game, ticket) as client:
                        self.take(client, 10003)
                        self.create(client, name)
                        config = self.take(client, 12035, repeated=True)
                        self.assertEqual([(field, value) for field, value in config if field == 1463], expected)

    def test_only_confirmed_star_shift_changes_current_properties_and_survives_restart(self):
        """Check preview, role isolation, retries, atomic writes and restoration over TCP."""
        factory = partial(GlobalGameServer, constellation=PROFILE)
        serve = partial(
            self.serve,
            bag=constellation.BAG,
            starting_stats=constellation.fixture.LAB_STARTING_STATS,
            game_factory=factory,
        )
        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternShift")
                self.read_scene(client, role, config={587: 0, 1463: 1})
                self.assertTrue(game.grant_item("local", role, constellation.DUST, 4))
                self.assertTrue(game.grant_item("local", role, constellation.CHIP, 1))
                client.send(12493, FIRST_SLOT)
                self.flush_commands(client)
                self.acknowledge(client, 3, ORIGINAL, (0, 0))

                before = tuple(database.iterdump())
                for message, payload in (
                    (12905, FIRST_SLOT),
                    (12493, SECOND_SLOT),
                    (12493, FIRST_SLOT * 2),
                    (12905, integer(2, FIRST)),
                    (12493, b"\x08\x80"),
                ):
                    client.send(message, payload)
                    self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                client.send(12411, FIRST_SLOT + integer(2, 0))
                self.take(client, 10408)
                self.take(client, 10408)
                self.assert_current(client, ORIGINAL, (1, 0))
                self.assertEqual(self.take(client, 10444), {1: 1, 2: FIRST})

                before = tuple(database.iterdump())
                for _ in range(2):
                    client.send(12493, FIRST_SLOT)
                    self.assertEqual(self.take(client, 10621), PREVIEW)
                    self.flush_commands(client)
                client.send(12905, SECOND_SLOT)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                client.send(12411, SECOND_SLOT + integer(2, 0))
                self.take(client, 10408)
                self.assert_current(client, ORIGINAL, (1, 1))
                self.assertEqual(self.take(client, 10444), {1: 1, 2: SECOND})
                client.send(11386, integer(1, 2))
                self.assertEqual(self.take(client, 12737), {1: 2})
                self.select(client, role)
                self.acknowledge(client, 1, ORIGINAL, (1, 1))
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)
                client.send(12493, FIRST_SLOT)
                self.assertEqual(self.take(client, 10621), PREVIEW)

            _, other_ticket = self.ticket(web, constellation.fixture.OTHER_KEY)
            with self.connect(game, other_ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 1})
                other = self.create(client, "OtherShift")
                self.assertNotEqual(other, role)
                self.read_scene(client, other, config={587: 0, 1463: 1})
                self.acknowledge(client, 0, ORIGINAL, (0, 0))
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)

            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                self.select(client, role)
                self.acknowledge(client, 1, ORIGINAL, (1, 1))
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)
                client.send(12493, FIRST_SLOT)
                self.assertEqual(self.take(client, 10621), PREVIEW)
                with database:
                    database.execute("""
                        CREATE TRIGGER reject_star_shift BEFORE INSERT ON global_constellation_shifts
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before_failed_confirm = tuple(database.iterdump())
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before_failed_confirm)
                with database:
                    database.execute("DROP TRIGGER reject_star_shift")

                bag_before = database.execute("SELECT * FROM global_bag ORDER BY guid").fetchall()
                client.send(12905, SECOND_SLOT)
                self.flush_commands(client)
                client.send(12905, FIRST_SLOT)
                self.assert_current(client, REPLACEMENT, (1, 1))
                self.assertEqual(database.execute("SELECT * FROM global_bag ORDER BY guid").fetchall(), bag_before)
                saved = tuple(database.iterdump())
                client.send(12905, FIRST_SLOT)
                client.send(12493, FIRST_SLOT)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), saved)

        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                self.select(client, role)
                self.acknowledge(client, 1, REPLACEMENT, (1, 1))
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)

    def test_costed_star_shift_previews_free_and_spends_only_on_confirm(self):
        """Keep the free preview and commit material with the replacement once."""
        factory = partial(GlobalGameServer, constellation=COSTED_PROFILE)
        serve = partial(
            self.serve,
            bag=constellation.BAG,
            starting_stats=constellation.fixture.LAB_STARTING_STATS,
            game_factory=factory,
        )
        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "CostedShift")
                self.read_scene(client, role, config={587: 0, 1463: 1})
                self.acknowledge(client, 0, ORIGINAL, (0, 0))
                client.send(12493, FIRST_SLOT)
                self.assertEqual(self.take(client, 10621), PREVIEW)
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)

            self.assertTrue(game.grant_item("local", role, constellation.CHIP, 2))
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                self.select(client, role)
                self.acknowledge(client, 1, ORIGINAL, (0, 0))
                client.send(12493, FIRST_SLOT)
                self.assertEqual(self.take(client, 10621), PREVIEW)
                with database:
                    database.execute("""
                        CREATE TRIGGER reject_costed_shift BEFORE INSERT ON global_constellation_shifts
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before = tuple(database.iterdump())
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    database.execute("DROP TRIGGER reject_costed_shift")

                client.send(12905, FIRST_SLOT)
                self.take(client, 10408)
                self.assert_current(client, REPLACEMENT, (0, 0))
                self.assertEqual(
                    database.execute("SELECT COUNT(*) FROM global_bag WHERE character_id = ?", (role,)).fetchone()[0], 0
                )
                settled = tuple(database.iterdump())
                client.send(12905, FIRST_SLOT)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), settled)

        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                self.select(client, role)
                self.acknowledge(client, 0, REPLACEMENT, (0, 0))

    def test_confirmed_properties_survive_loss_of_the_confirmation_snapshot(self):
        """Recover the confirmed state when the reply fails after the database commit."""
        factory = partial(GlobalGameServer, constellation=PROFILE)
        serve = partial(
            self.serve,
            bag=constellation.BAG,
            starting_stats=constellation.fixture.LAB_STARTING_STATS,
            game_factory=factory,
        )
        reply = GameHandler.reply

        def drop_confirmed_snapshot(handler, message, body):
            """Fail only the reply carrying the replacement's committed properties."""
            if message == 11138 and integer(4, REPLACEMENT["element_id"]) in body:
                raise BrokenPipeError("fixture drops the confirmed planet snapshot")
            return reply(handler, message, body)

        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LostShift")
                self.read_scene(client, role, config={587: 0, 1463: 1})
                self.acknowledge(client, 0, ORIGINAL, (0, 0))
                client.send(12493, FIRST_SLOT)
                self.assertEqual(self.take(client, 10621), PREVIEW)
                with patch.object(GameHandler, "reply", drop_confirmed_snapshot):
                    client.send(12905, FIRST_SLOT)
                    self.assertIsNone(client.receive_before_disconnect())

        with serve() as (web, game):
            _, ticket = self.ticket(web, constellation.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                self.select(client, role)
                self.acknowledge(client, 0, REPLACEMENT, (0, 0))
