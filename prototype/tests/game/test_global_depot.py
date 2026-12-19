import sqlite3
import tempfile
import unittest
from pathlib import Path

from protocol.fixture_fields import blob, integer

from pwm.game.global_depot import (
    DEPOT_SCHEMA,
    DepotProfile,
    depot_from_tables,
    depot_item_guid,
    load_depot,
    move_depot,
)
from pwm.game.global_inventory import BAG_SCHEMA, KITBAG_SCHEMA, BagItem, BagProfile, Stack, add_items, load_bag


class GlobalDepotTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.execute(BAG_SCHEMA)
        self.database.execute(DEPOT_SCHEMA)
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
        self.bag = BagProfile(
            2,
            {
                6000: BagItem(9999, True),
                6100: BagItem(9999, True),
                1000: BagItem(99, True),
            },
        )
        self.depot = DepotProfile(1, frozenset({6000, 6100}), {})
        with self.database:
            add_items(self.database, 1, self.bag, 6000, 4)

    def move(self, guid, *, role=1, deposit=True):
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return move_depot(self.database, role, self.bag, self.depot, guid, deposit=deposit)

    def test_round_trip_preserves_guid_binding_and_quantity(self):
        stack = load_bag(self.database, 1)[0]
        self.assertEqual(stack, Stack(6000, stack.guid, True, 4))

        self.assertEqual(self.move(stack.guid), (0, 0, stack))
        self.assertEqual(load_bag(self.database, 1), {})
        self.assertEqual(load_depot(self.database, 1), {0: stack})

        self.assertEqual(self.move(stack.guid, deposit=False), (0, 0, stack))
        self.assertEqual(load_bag(self.database, 1), {0: stack})
        self.assertEqual(load_depot(self.database, 1), {})

    def test_denies_foreign_repeated_and_ineligible_requests(self):
        stack = load_bag(self.database, 1)[0]
        with self.database:
            quest_item = add_items(self.database, 1, self.bag, 1000, 1)[1]
        self.assertIsNone(self.move(stack.guid, role=2))
        self.assertIsNone(self.move(quest_item.guid))
        self.assertEqual(load_bag(self.database, 1), {0: stack, 1: quest_item})

        self.assertEqual(self.move(stack.guid), (0, 0, stack))
        self.assertIsNone(self.move(stack.guid))
        self.assertIsNone(self.move(stack.guid, role=2, deposit=False))
        self.assertEqual(load_depot(self.database, 1), {0: stack})
        self.assertEqual(load_depot(self.database, 2), {})

        self.assertEqual(self.move(stack.guid, deposit=False), (0, 0, stack))
        self.assertIsNone(self.move(stack.guid, deposit=False))
        self.assertEqual(load_bag(self.database, 1), {0: stack, 1: quest_item})
        self.assertEqual(load_bag(self.database, 2), {})

    def test_full_destination_leaves_both_packs_unchanged(self):
        stack = load_bag(self.database, 1)[0]
        self.move(stack.guid)
        with self.database:
            mana = add_items(self.database, 1, self.bag, 6100, 2)[0]
            quest_item = add_items(self.database, 1, self.bag, 1000, 1)[1]
        self.assertNotEqual(stack.guid, mana.guid)

        self.assertIsNone(self.move(mana.guid))
        self.assertIsNone(self.move(stack.guid, deposit=False))
        self.assertEqual(load_bag(self.database, 1), {0: mana, 1: quest_item})
        self.assertEqual(load_depot(self.database, 1), {0: stack})

    def test_denies_withdrawal_when_client_storage_flag_disallows_item(self):
        bag_before = load_bag(self.database, 1)
        with self.database:
            quest_item = add_items(self.database, 2, self.bag, 1000, 1)[0]
            self.database.execute("DELETE FROM global_bag WHERE guid = ?", (quest_item.guid,))
            self.database.execute(
                """
                INSERT INTO global_depot (guid, character_id, slot, item_id, bound, quantity)
                VALUES (?, 1, 0, ?, ?, ?)
            """,
                (quest_item.guid, quest_item.item_id, quest_item.bound, quest_item.quantity),
            )

        self.assertIsNone(self.move(quest_item.guid, deposit=False))
        self.assertEqual(load_bag(self.database, 1), bag_before)
        self.assertEqual(load_depot(self.database, 1), {0: quest_item})

    def test_caller_transaction_restores_source_after_write_failure(self):
        stack = load_bag(self.database, 1)[0]
        self.database.execute("""
            CREATE TRIGGER reject_deposit BEFORE INSERT ON global_depot
            BEGIN SELECT RAISE(ABORT, 'rejected deposit'); END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "rejected deposit"):
            self.move(stack.guid)
        self.assertEqual(load_bag(self.database, 1), {0: stack})
        self.assertEqual(load_depot(self.database, 1), {})

    def test_knapsack_deposit_preserves_source_if_destination_write_is_ignored(self):
        bag = BagProfile(60, {5000: BagItem(999, True)})
        depot = DepotProfile(1, frozenset({5000}), {})
        with self.database:
            self.database.execute(KITBAG_SCHEMA)
            stack = add_items(self.database, 1, bag, 5000, 3, kitbag=True)[0]
            self.database.execute("""
                CREATE TRIGGER ignore_deposit BEFORE INSERT ON global_depot
                BEGIN SELECT RAISE(IGNORE); END
            """)

        with self.assertRaises(sqlite3.IntegrityError), self.database:
            self.database.execute("BEGIN IMMEDIATE")
            move_depot(self.database, 1, bag, depot, stack.guid, deposit=True, source_kitbag=True)
        self.assertEqual(load_bag(self.database, 1, kitbag=True), {0: stack})
        self.assertEqual(load_depot(self.database, 1), {})

    def test_depot_profile_reads_storage_eligibility_and_dialogue_radius_from_jd_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            tables = Path(directory)
            (tables / "CommonItem_JD.txt").write_text(
                "Id\tIsCanStorage\n6000\t1\n6100\t1\n1000\t0\n36179\t1\n",
                encoding="utf-8",
            )
            (tables / "NpcAttr_JD.txt").write_text(
                "Id\tDialogID\tDialogRadius\n3419\t381\t2\n5683\t381\t2\n7001\t381\t2.5\n"
                "7002\t808\t10\n7003\t381\t-1\n",
                encoding="utf-8",
            )
            (tables / "NpcDialog_JD.txt").write_text(
                "Id\tOptionText1\n381\tOpen the Depot\n808\tOpen the Depot\n",
                encoding="utf-8",
            )
            self.assertEqual(
                depot_from_tables(tables, self.bag, npc_data_ids={3419, 5683, 7001, 7002, 7003}),
                DepotProfile(25, frozenset({6000, 6100}), {3419: 2, 5683: 2, 7001: 2.5}),
            )

    def test_request_has_exactly_one_valid_guid(self):
        self.assertEqual(depot_item_guid(integer(1, 23)), 23)
        for payload in (
            b"",
            b"\x08",
            integer(1, 0),
            integer(1, 2**63),
            integer(2, 23),
            integer(1, 23) * 2,
            integer(1, 23) + integer(2, 4),
            blob(1, b"x"),
        ):
            with self.subTest(payload=payload):
                self.assertIsNone(depot_item_guid(payload))


if __name__ == "__main__":
    unittest.main()
