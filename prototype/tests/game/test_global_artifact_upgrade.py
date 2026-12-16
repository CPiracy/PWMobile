"""Verify an authored artifact base-level upgrade through Global TCP."""

import unittest
from contextlib import closing
from functools import partial

import test_global_artifacts as equipment

from pwm.game.global_artifacts import ArtifactPack
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import parse_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

MATERIAL = 871411
BAG = {"slots": 2, "items": {str(MATERIAL): {"max_stack": 2, "bound": True}}}
PROFILE = equipment.PROFILE | {
    "artifacts": equipment.PROFILE["artifacts"]
    | {
        str(equipment.FIRST): equipment.PROFILE["artifacts"][str(equipment.FIRST)]
        | {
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
        self.check_upgrade(PROFILE, 0)

    def test_upgrade_price_requires_nonnegative_whole_silver(self):
        item = str(equipment.FIRST)
        artifact = PROFILE["artifacts"][item]
        for cost in (False, -1, 0.1, "5000", 2**64):
            material = artifact["upgrade_material"] | {"silver_cost": cost}
            profile = PROFILE | {"artifacts": {item: artifact | {"upgrade_material": material}}}
            with self.subTest(cost=cost), self.assertRaisesRegex(ValueError, "Artifact upgrade"):
                ArtifactPack.parse(profile, parse_bag(BAG))

    def test_paid_upgrade_requires_full_balance_and_rolls_back_both_costs(self):
        item = str(equipment.FIRST)
        artifacts = PROFILE["artifacts"].copy()
        material = artifacts[item]["upgrade_material"] | {"silver_cost": 5000}
        artifacts[item] = artifacts[item] | {"upgrade_material": material}
        self.check_upgrade(PROFILE | {"artifacts": artifacts}, 5000)

    def test_equipment_applies_only_the_active_bonus_and_restores_it_once(self):
        items = PROFILE["artifacts"].copy()
        first, second = str(equipment.FIRST), str(equipment.SECOND)
        items[first] = items[first] | {
            "max_hp_bonus": 16,
            "equipped_rating": 266,
            "upgrade_material": {"item_id": MATERIAL, "quantity": 1, "max_hp_bonus": 24, "equipped_rating": 274},
        }
        items[second] = items[second] | {"minimum_level": 1, "max_hp_bonus": 12, "equipped_rating": 262}
        factory = partial(GlobalGameServer, artifacts=PROFILE | {"artifacts": items})
        serve = partial(self.serve, bag=BAG, starting_stats=equipment.fixture.LAB_STARTING_STATS, game_factory=factory)
        with serve() as (web, game):
            _, ticket = self.ticket(web, equipment.fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternBonus")
                self.read_scene(client, role, config=equipment.PACK_CONFIG)
                for pos, item in ((0, equipment.FIRST), (2, equipment.SECOND)):
                    self.assertTrue(game.prepare_artifact("local", role, pos, item))
                client.send(10276, integer(1, 1))
                self.take(client, 11127, repeated=True)
                self.take(client, 11606)
                self.take(client, 12432)
                self.assertTrue(game.grant_item("local", role, MATERIAL, 1))
                self.take(client, 10408)
                client.send(12688, integer(1, 0))
                self.assertEqual(self.take(client, 12673), {1: 0})
                stats = self.take(client, 12432)
                self.assertEqual((stats[5], stats[14]), (65, 266))
                with database:
                    database.execute("""
                        CREATE TRIGGER reject_hp BEFORE UPDATE OF max_hp ON global_role_stats
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before = tuple(database.iterdump())
                client.send(12503, integer(1, 0))
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    database.execute("DROP TRIGGER reject_hp")
                client.send(12503, integer(1, 0))
                self.take(client, 10408)
                self.take(client, 11127, repeated=True)
                self.assertEqual(self.take(client, 12432)[5], 73)
                with database:
                    database.execute("UPDATE global_role_stats SET hp = max_hp WHERE character_id = ?", (role,))
                for pos, maximum in ((2, 61), (0, 73)):
                    client.send(12688, integer(1, pos))
                    self.assertEqual(self.take(client, 12673), {1: pos})
                    stats = self.take(client, 12432)
                    self.assertEqual((stats[2], stats[5]), (61, maximum))
                    self.assertEqual(stats[14], 262 if pos == 2 else 274)
        with serve() as (web, _), closing(web.connect()) as database:
            row = database.execute(
                "SELECT hp, max_hp FROM global_role_stats WHERE character_id = ?", (role,)
            ).fetchone()
            self.assertEqual(tuple(row), (61, 73))
        with self.serve(bag=BAG, starting_stats=equipment.fixture.LAB_STARTING_STATS) as (web, _):
            with closing(web.connect()) as database, database:
                row = database.execute("SELECT hp, max_hp FROM global_role_stats WHERE character_id = ?", (role,))
                self.assertEqual(tuple(row.fetchone()), (49, 49))
                database.execute("ALTER TABLE global_active_artifact DROP COLUMN applied_max_hp")
        with serve() as (web, _), closing(web.connect()) as database:
            row = database.execute("SELECT hp, max_hp FROM global_role_stats WHERE character_id = ?", (role,))
            self.assertEqual(tuple(row.fetchone()), (49, 73))

    def check_upgrade(self, profile, price):
        factory = partial(GlobalGameServer, artifacts=profile)
        serve = partial(self.serve, bag=BAG, starting_stats=equipment.fixture.LAB_STARTING_STATS, game_factory=factory)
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
                if price:
                    self.assertEqual(self.take(client, 12432)[10], 0)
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
                if price:
                    with database:
                        save_wallet_balance(database, role, SILVER_COIN, price - 1)
                    before = tuple(database.iterdump())
                    client.send(12503, request)
                    self.flush_commands(client)
                    self.assertEqual(tuple(database.iterdump()), before)
                    with database:
                        save_wallet_balance(database, role, SILVER_COIN, price + 7)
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
                if price:
                    self.assertEqual(self.take(client, 12432)[10], 7)
                    self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 7)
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
                self.assertEqual(
                    [dict(scalar_fields(entry)) for _, entry in snapshot[:2]], [upgraded, equipment.PACK[1]]
                )
                self.assertEqual(snapshot[2:], [(2, 0), (3, 0), (4, 4)])
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), remaining_item)
                if price:
                    self.assertEqual(self.take(client, 12432)[10], 7)
                self.take(client, 12432)
