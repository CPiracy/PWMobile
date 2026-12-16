"""Verify authored artifact equipment selection through Global loopback TCP."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields

FIRST, SECOND = 871301, 871302
PACK_CONFIG = {587: 0, 942: 1}
SYNC_CONFIG = PACK_CONFIG | {957: 1}
PROFILE = {
    "capacity": 4,
    "artifacts": {
        str(FIRST): {"minimum_level": 1, "quality": 1, "color": 2, "base_level": 2},
        str(SECOND): {"minimum_level": 5, "quality": 3, "color": 4, "base_level": 6},
    },
}
PACK = [{1: FIRST, 2: 1, 3: 2, 6: 0, 7: 2, 8: 2**64 - 1}, {1: SECOND, 2: 3, 3: 4, 6: 2, 7: 6, 8: 2**64 - 1}]


class GlobalArtifactTest(unittest.TestCase):
    """Run the authored artifact profile with the project's Global fixture."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def acknowledge(self, client, pack, equipped):
        """Check the dedicated artifact pack and active position on scene entry.

        Args:
            client: Active connection that has received its scene assignment.
            pack: Expected artifact properties and pack positions.
            equipped: Expected active position or -1 for no selection.
        """
        client.send(10276, integer(1, 1))
        snapshot = self.take(client, 11127, repeated=True)
        expected_position = 2**64 - 1 if equipped == -1 else equipped
        self.assertEqual(snapshot[len(pack) :], [(2, 0), (3, expected_position), (4, 4)])
        self.assertEqual([tag for tag, _ in snapshot[: len(pack)]], [1] * len(pack))
        self.assertEqual([dict(scalar_fields(entry)) for _, entry in snapshot[: len(pack)]], pack)
        self.take(client, 12432)

    def test_artifact_selection_requires_owned_position_and_restores_replacement(self):
        """Equip and replace owned artifacts through verified positions and restore the active one."""
        factory = partial(GlobalGameServer, artifacts=PROFILE)
        serve = partial(self.serve, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternRelic")
                self.read_scene(client, role, config=PACK_CONFIG)
                self.assertFalse(game.prepare_artifact("second", role, 0, FIRST))
                self.assertFalse(game.prepare_artifact("local", role, 4, FIRST))
                self.assertFalse(game.prepare_artifact("local", role, 0, 871399))
                self.assertTrue(game.prepare_artifact("local", role, 0, FIRST))
                self.assertTrue(game.prepare_artifact("local", role, 2, SECOND))
                self.assertFalse(game.prepare_artifact("local", role, 0, SECOND))
                client.send(12688, integer(1, 0))
                self.flush_commands(client)
                self.acknowledge(client, PACK, -1)

                before = tuple(database.iterdump())
                for payload in (
                    b"",
                    b"\x08\x80",
                    integer(2, 0),
                    integer(1, 0) * 2,
                    integer(1, -1),
                    integer(1, 1),
                    integer(1, 2),
                    integer(1, 4),
                ):
                    with self.subTest(payload=payload.hex()):
                        client.send(12688, payload)
                        self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                client.send(12688, integer(1, 0))
                self.assertEqual(self.take(client, 12673), {1: 0})
                first_selection = tuple(database.iterdump())
                client.send(12688, integer(1, 0))
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), first_selection)

                with database:
                    database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (role,))
                    database.execute("""
                        CREATE TRIGGER reject_artifact BEFORE UPDATE ON global_active_artifact
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                first_selection = tuple(database.iterdump())
                client.send(12688, integer(1, 2))
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), first_selection)
                with database:
                    database.execute("DROP TRIGGER reject_artifact")
                client.send(12688, integer(1, 2))
                self.assertEqual(self.take(client, 12673), {1: 2})

            _, other_ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, other_ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 1})
                other = self.create(client, "OtherRelic")
                self.assertNotEqual(other, role)
                self.read_scene(client, other, config=PACK_CONFIG)
                self.acknowledge(client, [], -1)
                before = tuple(database.iterdump())
                client.send(12688, integer(1, 0))
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=5, config=PACK_CONFIG)
                self.acknowledge(client, PACK, 2)
