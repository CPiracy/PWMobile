"""Verify an authored artifact Sync step through Global TCP."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial

import test_global_artifacts as equipment
import test_global_practice as practice_fixture

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import parse_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

UNOWNED = 871303
PROFILE = equipment.PROFILE | {
    "artifacts": equipment.PROFILE["artifacts"]
    | {
        str(equipment.FIRST): equipment.PROFILE["artifacts"][str(equipment.FIRST)] | {"initial_sync_level": 2},
        str(UNOWNED): equipment.PROFILE["artifacts"][str(equipment.FIRST)] | {"initial_sync_level": 2},
    },
}


class GlobalArtifactSyncTest(unittest.TestCase):
    """Check the client-facing artifact Sync operation."""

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

    def test_war_drum_sync_spends_scroll_and_silver_once(self):
        """Check the selected War Drum price and persist one charged Sync step."""
        profile = {
            "capacity": 4,
            "artifacts": {
                "13": {
                    "minimum_level": 119,
                    "quality": 0,
                    "color": 3,
                    "base_level": 2,
                    "initial_sync_level": 2,
                    "sync_physical_attack": [8, 12],
                    "sync_rating": [124, 132],
                    "sync_cost": {"item_id": 130021, "quantity": 1, "silver_cost": 5000, "minimum_xiu_zhen": 100},
                }
            },
        }
        practice = {"xiu_zhen": {"role_id": 1, "level": 100}, "nodes": None}
        bag = {"slots": 4, "items": {"130021": {"max_stack": 99, "bound": True}}}
        bag = replace(parse_bag(bag), physical_attack_base=(30, 30))
        factory = partial(GlobalGameServer, artifacts=profile, practice=practice)
        request = integer(1, 13) + integer(2, 3)
        with (
            self.serve(bag=bag, starting_stats=equipment.fixture.LAB_STARTING_STATS, game_factory=factory) as (
                web,
                game,
            ),
            closing(web.connect()) as database,
        ):
            role = game.create_role("local", "WarDrumSync", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertEqual(game.physical_attack_report(role)["effective"], (30, 30))
            self.assertTrue(game.prepare_artifact("local", role, 0, 13))
            self.assertTrue(game.prepare_artifact("local", role, 1, 13))
            self.assertEqual(game.physical_attack_report(role)["effective"], (38, 38))
            self.assertTrue(game.grant_item("local", role, 130021, 1))
            with database:
                database.execute("UPDATE global_role_stats SET level = 119 WHERE character_id = ?", (role,))
                save_wallet_balance(database, role, SILVER_COIN, 4999)
            for reentry in (False, True):
                with self.connect(game, self.ticket(web, equipment.fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.read_scene(client, role, level=119, config=equipment.SYNC_CONFIG)
                    client.send(10276, integer(1, 1))
                    self.take(client, 11127, repeated=True)
                    snapshot = self.take(client, 12789)
                    self.assertEqual(dict(scalar_fields(snapshot[1])), {1: 13, 2: 1, 3: 3 if reentry else 2})
                    practice_fixture.GlobalPracticeTest.replies(self, client)
                    messages = game.client_properties("local", role)["messages"]
                    for message, tag in (("10333", "34"), ("12432", "14")):
                        self.assertEqual(messages[message]["fields"][tag]["value"], 132 if reentry else 124)
                    if reentry:
                        self.assertEqual(game.physical_attack_report(role)["effective"], (42, 42))
                        self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 0)
                        break
                    before = tuple(database.iterdump())
                    client.send(11520, request)
                    self.flush_commands(client)
                    self.assertEqual(tuple(database.iterdump()), before)
                    with database:
                        save_wallet_balance(database, role, SILVER_COIN, 5000)
                    game.practice_xiu_zhen = (role, 99)
                    before = tuple(database.iterdump())
                    client.send(11520, request)
                    self.flush_commands(client)
                    self.assertEqual(tuple(database.iterdump()), before)
                    game.practice_xiu_zhen = (role, 100)
                    with database:
                        database.execute("""
                            CREATE TRIGGER reject_paid_sync BEFORE INSERT ON global_artifact_sync_levels
                            BEGIN SELECT RAISE(IGNORE); END
                        """)
                    before = tuple(database.iterdump())
                    client.send(11520, request)
                    self.flush_commands(client)
                    self.assertEqual(tuple(database.iterdump()), before)
                    with database:
                        database.execute("DROP TRIGGER reject_paid_sync")
                    client.send(11520, request)
                    self.take(client, 10408)
                    self.assertEqual(self.take(client, 12432)[10], 0)
                    updated = self.take(client, 12789)
                    self.assertEqual(dict(scalar_fields(updated[1])), {1: 13, 2: 1, 3: 3})
                    self.assertEqual(updated[2], 1)
                    stats = self.take(client, 12432)
                    self.assertEqual((stats[39], stats[14]), (42, 132))
                    self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 0)
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 0)
                    before = tuple(database.iterdump())
                    client.send(11520, request)
                    self.flush_commands(client)
                    self.assertEqual(tuple(database.iterdump()), before)

    def test_artifact_sync_refuses_invalid_requests_and_persists_upgrade(self):
        """Check Sync data by BaseId on entry, refusal, upgrade and re-entry."""
        serve = partial(
            self.serve,
            starting_stats=equipment.fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, artifacts=PROFILE),
        )
        request = integer(1, equipment.FIRST) + integer(2, 3)
        with serve() as (web, game):
            _, ticket = self.ticket(web, equipment.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternSync")
                self.read_scene(client, role, config=equipment.SYNC_CONFIG)
                self.assertTrue(game.prepare_artifact("local", role, 0, equipment.FIRST))
                self.assertTrue(game.prepare_artifact("local", role, 2, equipment.SECOND))
                client.send(11520, request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11127, repeated=True)
                initial = self.take(client, 12789)
                self.assertEqual(dict(scalar_fields(initial[1])), {1: equipment.FIRST, 2: 1, 3: 2})
                self.assertEqual(initial[2], 0)
                self.take(client, 12432)

                initial_state = tuple(database.iterdump())
                for invalid in (
                    b"",
                    request + integer(1, equipment.FIRST),
                    integer(1, equipment.SECOND) + integer(2, 3),
                    integer(1, UNOWNED) + integer(2, 3),
                    integer(1, equipment.FIRST) + integer(2, 4),
                ):
                    with self.subTest(payload=invalid.hex()):
                        client.send(11520, invalid)
                        self.flush_commands(client)
                        self.assertEqual(tuple(database.iterdump()), initial_state)

                with database:
                    database.execute("""
                        CREATE TRIGGER reject_artifact_sync BEFORE INSERT ON global_artifact_sync_levels
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                blocked_state = tuple(database.iterdump())
                client.send(11520, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), blocked_state)
                with database:
                    database.execute("DROP TRIGGER reject_artifact_sync")

                client.send(11520, request)
                changed = self.take(client, 12789)
                self.assertEqual(dict(scalar_fields(changed[1])), {1: equipment.FIRST, 2: 1, 3: 3})
                self.assertEqual(changed[2], 1)
                saved = tuple(database.iterdump())
                client.send(11520, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), saved)

        with serve() as (web, game):
            _, ticket = self.ticket(web, equipment.fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config=equipment.SYNC_CONFIG)
                client.send(10276, integer(1, 1))
                self.take(client, 11127, repeated=True)
                restored = self.take(client, 12789)
                self.assertEqual(dict(scalar_fields(restored[1])), {1: equipment.FIRST, 2: 1, 3: 3})
                self.assertEqual(restored[2], 0)
