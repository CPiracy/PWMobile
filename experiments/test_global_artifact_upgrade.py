"""Verify an authored artifact base-level upgrade through Global TCP."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer, scalar_fields
import test_global_artifacts as equipment


MATERIAL = 871411
BAG = {"slots": 2, "items": {str(MATERIAL): {"max_stack": 2, "bound": True}}}
PROFILE = equipment.PROFILE | {
    "artifacts": equipment.PROFILE["artifacts"] | {
        str(equipment.FIRST): equipment.PROFILE["artifacts"][str(equipment.FIRST)] | {
            "upgrade_material": {"item_id": MATERIAL, "quantity": 3},
        },
    },
}


class GlobalArtifactUpgradeTest(unittest.TestCase):
    """Run the normal base-level upgrade in the authored artifact profile."""

    fixture = equipment.GlobalArtifactTest
    setUp = fixture.setUp
    serve = fixture.serve
    ticket = fixture.ticket
    connect = fixture.connect
    take_body = fixture.take_body
    take = fixture.take
    create = fixture.create
    read_scene = fixture.read_scene
    flush_commands = fixture.flush_commands

    def test_artifact_upgrade_spends_once_and_restores_the_changed_entry(self):
        """Check the normal request, one-entry update, rollback, repeat and re-entry."""
        factory = partial(GlobalGameServer, artifacts=PROFILE)
        serve = partial(self.serve, bag=BAG, starting_stats=equipment.fixture.LAB_STARTING_STATS,
                        game_factory=factory)
        request = integer(1, 0)
        upgraded = equipment.PACK[0] | {7: 3}

        with serve() as (web, game):
            _, ticket = self.ticket(web, equipment.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternRefine")
                self.read_scene(client, role, config=equipment.PACK_CONFIG)
                self.assertTrue(game.prepare_artifact("local", role, 0, equipment.FIRST))
                self.assertTrue(game.prepare_artifact("local", role, 2, equipment.SECOND))
                client.send(12503, request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                initial = self.take(client, 11127, repeated=True)
                self.assertEqual([dict(scalar_fields(entry)) for _, entry in initial[:2]], equipment.PACK)
                self.take(client, 11606)
                self.take(client, 12432)

                client.send(12688, request)
                self.assertEqual(self.take(client, 12673), {1: 0})
                before = tuple(database.iterdump())
                for payload in (b"", request * 2, integer(1, 2), integer(1, 1), integer(1, -1), request):
                    with self.subTest(payload=payload.hex()):
                        client.send(12503, payload)
                        self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                self.assertTrue(game.grant_item("local", role, MATERIAL, 4))
                for _ in range(2):
                    self.take(client, 10408)
                with database:
                    database.execute("""
                        CREATE TRIGGER reject_artifact_upgrade BEFORE INSERT ON global_artifact_levels
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before_write_failure = tuple(database.iterdump())
                client.send(12503, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before_write_failure)
                with database:
                    database.execute("DROP TRIGGER reject_artifact_upgrade")

                client.send(12503, request)
                cleared, remaining = (self.take(client, 10408) for _ in range(2))
                self.assertEqual((cleared[2], dict(scalar_fields(cleared[3]))[4]), (0, 0))
                remaining_item = dict(scalar_fields(remaining[3]))
                self.assertEqual((remaining[2], remaining_item[1], remaining_item[4]), (1, MATERIAL, 1))
                update = self.take(client, 11127, repeated=True)
                self.assertEqual(update[0][0], 1)
                self.assertEqual(dict(scalar_fields(update[0][1])), upgraded)
                self.assertEqual(update[1:], [(2, 1), (3, 0)])
                saved = tuple(database.iterdump())
                client.send(12503, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), saved)

        with serve() as (web, game):
            _, ticket = self.ticket(web, equipment.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config=equipment.PACK_CONFIG)
                client.send(10276, integer(1, 1))
                snapshot = self.take(client, 11127, repeated=True)
                self.assertEqual([dict(scalar_fields(entry)) for _, entry in snapshot[:2]],
                                 [upgraded, equipment.PACK[1]])
                self.assertEqual(snapshot[2:], [(2, 0), (3, 0), (4, 4)])
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), remaining_item)
                self.take(client, 12432)
