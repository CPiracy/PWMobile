"""Verify authored artifact acquisition through a configured backpack item."""

import unittest
from contextlib import closing
from functools import partial

import test_global_artifacts as fixture

from pwm.game.global_artifacts import ARTIFACT_PACK, ARTIFACT_SYNC_DATA, EQUIP_ARTIFACT, UPGRADE_ARTIFACT_SYNC
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import BACKPACK, USE_ITEM
from pwm.protocol.global_wire import integer, scalar_fields

MATERIAL, OCCUPIED_MATERIAL = 871411, 871412
PROFILE = fixture.PROFILE | {
    "artifacts": fixture.PROFILE["artifacts"]
    | {
        str(fixture.SECOND): fixture.PROFILE["artifacts"][str(fixture.SECOND)]
        | {
            "minimum_level": 1,
            "acquisition_material": {"item_id": MATERIAL, "position": 1},
            "initial_sync_level": 1,
            "sync_rating": [12, 16],
        },
        "871303": fixture.PROFILE["artifacts"][str(fixture.FIRST)]
        | {
            "acquisition_material": {"item_id": OCCUPIED_MATERIAL, "position": 0},
        },
    },
}
BAG = {
    "slots": 3,
    "items": {
        str(MATERIAL): {"max_stack": 3, "bound": True},
        str(OCCUPIED_MATERIAL): {"max_stack": 3, "bound": True},
    },
}


class GlobalArtifactAcquisitionTest(unittest.TestCase):
    """Use a local Global listener with synthetic acquisition items."""

    setUp = fixture.fixture.GlobalGameTest.setUp
    serve = fixture.fixture.GlobalGameTest.serve
    ticket = fixture.fixture.GlobalGameTest.ticket
    connect = fixture.fixture.GlobalGameTest.connect
    take_body = fixture.fixture.GlobalGameTest.take_body
    take = fixture.fixture.GlobalGameTest.take
    create = fixture.fixture.GlobalGameTest.create
    read_scene = fixture.fixture.GlobalGameTest.read_scene
    flush_commands = fixture.fixture.GlobalGameTest.flush_commands

    def test_acquisition_consumes_only_after_owned_pack_insert_and_restores_for_equip_and_sync(self):
        """Preserve material on denial, then acquire once and use the pack after restart."""
        factory = partial(GlobalGameServer, artifacts=PROFILE)
        serve = partial(self.serve, bag=BAG, starting_stats=fixture.fixture.LAB_STARTING_STATS, game_factory=factory)
        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "AcquiredArtifact")
                self.read_scene(client, role, config=fixture.SYNC_CONFIG)
            self.assertTrue(game.prepare_artifact("local", role, 0, fixture.FIRST))

            _, ticket = self.ticket(web, fixture.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config=fixture.SYNC_CONFIG)
                client.send(10276, integer(1, 1))
                self.take(client, ARTIFACT_PACK, repeated=True)
                self.take(client, 11606)
                self.take(client, 12432)
                self.assertTrue(game.grant_item("local", role, OCCUPIED_MATERIAL, 2))
                self.assertTrue(game.grant_item("local", role, MATERIAL, 2))
                self.take(client, 10408)
                self.take(client, 10408)
                guids = {
                    item_id: guid
                    for item_id, guid in database.execute(
                        "SELECT item_id, guid FROM global_bag WHERE character_id = ?",
                        (role,),
                    )
                }

                def use(item_id):
                    client.send(
                        USE_ITEM, integer(1, BACKPACK) + integer(2, guids[item_id]) + integer(3, 1) + integer(4, 0)
                    )

                use(OCCUPIED_MATERIAL)
                self.flush_commands(client)
                self.assertEqual(
                    database.execute(
                        "SELECT quantity FROM global_bag WHERE guid = ?",
                        (guids[OCCUPIED_MATERIAL],),
                    ).fetchone()[0],
                    2,
                )

                for event, table in (("INSERT", "global_artifact_pack"), ("UPDATE", "global_bag")):
                    with self.subTest(table=table):
                        with database:
                            database.execute(f"""
                                CREATE TRIGGER reject_artifact_acquisition BEFORE {event} ON {table}
                                BEGIN SELECT RAISE(IGNORE); END
                            """)
                        use(MATERIAL)
                        self.flush_commands(client)
                        self.assertEqual(
                            database.execute(
                                "SELECT quantity FROM global_bag WHERE guid = ?",
                                (guids[MATERIAL],),
                            ).fetchone()[0],
                            2,
                        )
                        self.assertIsNone(
                            database.execute(
                                "SELECT 1 FROM global_artifact_pack WHERE character_id = ? AND data_id = ?",
                                (role, fixture.SECOND),
                            ).fetchone()
                        )
                        with database:
                            database.execute("DROP TRIGGER reject_artifact_acquisition")

                use(MATERIAL)
                self.take(client, 10408)
                pack = self.take(client, ARTIFACT_PACK, repeated=True)
                self.assertEqual(self.take(client, 12432)[14], 12)
                entries = [dict(scalar_fields(entry)) for tag, entry in pack if tag == 1]
                self.assertEqual([(entry[1], entry[6]) for entry in entries], [(fixture.FIRST, 0), (fixture.SECOND, 1)])
                self.assertEqual(
                    database.execute(
                        "SELECT quantity FROM global_bag WHERE guid = ?",
                        (guids[MATERIAL],),
                    ).fetchone()[0],
                    1,
                )
                use(MATERIAL)
                self.flush_commands(client)
                self.assertEqual(
                    database.execute(
                        "SELECT quantity FROM global_bag WHERE guid = ?",
                        (guids[MATERIAL],),
                    ).fetchone()[0],
                    1,
                )

        def check_restored(client, position, level):
            """Verify that equipping and syncing leave the acquired item's properties intact.

            Args:
                client: Fresh connection to the restarted test server.
                position: Expected active slot or the unsigned sentinel for no selection.
                level: Expected sync level of the acquired item.
            """
            expected = [fixture.PACK[0], fixture.PACK[1] | {6: 1}]
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config=fixture.SYNC_CONFIG)
            client.send(10276, integer(1, 1))
            pack = self.take(client, ARTIFACT_PACK, repeated=True)
            self.assertEqual([dict(scalar_fields(entry)) for tag, entry in pack if tag == 1], expected)
            self.assertEqual([value for tag, value in pack if tag == 3], [position])
            sync = self.take(client, ARTIFACT_SYNC_DATA, repeated=True)
            self.assertEqual(dict(scalar_fields(sync[0][1])), {1: fixture.SECOND, 2: 1, 3: level})

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                check_restored(client, position=2**64 - 1, level=1)
                self.take(client, 11606)
                self.take(client, 10408)
                self.take(client, 10408)
                self.take(client, 12432)
                client.send(EQUIP_ARTIFACT, integer(1, 1))
                self.assertEqual(self.take(client, 12673), {1: 1})
                client.send(UPGRADE_ARTIFACT_SYNC, integer(1, fixture.SECOND) + integer(2, 2))
                changed = self.take(client, ARTIFACT_SYNC_DATA)
                self.assertEqual(dict(scalar_fields(changed[1])), {1: fixture.SECOND, 2: 1, 3: 2})
                self.assertEqual(changed[2], 1)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                check_restored(client, position=1, level=2)


if __name__ == "__main__":
    unittest.main()
