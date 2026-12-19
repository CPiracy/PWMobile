import sqlite3
import tempfile
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from protocol.examples import example_body
from protocol.fixture_fields import integer

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game.global_depot import (
    DEPOT_FLAGS_SCHEMA,
    DEPOT_SCHEMA,
    DepotProfile,
    depot_flags_message,
    depot_from_tables,
    load_depot,
    move_quick_depot,
    set_depot_flag,
)
from pwm.game.global_game import GameHandler
from pwm.game.global_inventory import BAG_SCHEMA, KITBAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.protocol.global_wire import transform


class QuickDepotTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = directory / "depot.sqlite"
        self.database = self.enterContext(closing(sqlite3.connect(self.path)))
        self.bag = BagProfile(4, {item: BagItem(99, True) for item in (5000, 6000, 6100, 6200)})
        self.depot = DepotProfile(2, frozenset({5000, 6000, 6100}), {}, {1: 1, 2: 10}, {5000: 1, 6000: 2, 6200: 1})
        with self.database:
            self.database.execute("PRAGMA foreign_keys = ON")
            self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
            for schema in (BAG_SCHEMA, KITBAG_SCHEMA, DEPOT_SCHEMA, DEPOT_FLAGS_SCHEMA):
                self.database.execute(schema)
            self.database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
            for role, item, amount, kitbag in (
                (1, 6000, 4, False),
                (1, 5000, 3, False),
                (1, 6200, 2, False),
                (1, 5000, 5, True),
                (2, 5000, 8, False),
            ):
                add_items(self.database, role, self.bag, item, amount, kitbag=kitbag)

    def flag(self, group, enabled, *, level=10):
        with self.database:
            return set_depot_flag(self.database, 1, self.depot, level, integer(1, group) + integer(2, enabled))

    def deposit(self, *, level=10):
        with self.database:
            self.database.execute("BEGIN IMMEDIATE")
            return move_quick_depot(self.database, 1, self.bag, self.depot, level, include_kitbag=True)

    def test_protocol_examples_round_trip_category_choices(self):
        """Apply the request examples and compare the resulting snapshot bytes."""
        for action, snapshot in (
            ("enable_group_two", "second_group_only"),
            ("disable_group_two", None),
            ("enable_same_item", "same_item_only"),
        ):
            with self.subTest(action=action), self.database:
                self.assertTrue(set_depot_flag(self.database, 1, self.depot, 10, example_body(11579, action)))
                if snapshot:
                    self.assertEqual(depot_flags_message(self.database, 1, self.depot), example_body(11057, snapshot))

    def test_selected_category_survives_reopen_and_moves_only_eligible_stacks(self):
        bag_before = load_bag(self.database, 1)
        kitbag_before = load_bag(self.database, 1, kitbag=True)
        foreign_bag = load_bag(self.database, 2)
        self.assertEqual(self.deposit(), [])
        self.assertTrue(self.flag(1, True))
        self.assertFalse(self.flag(2, True, level=9))
        self.assertFalse(self.flag(3, True))
        with closing(sqlite3.connect(self.path)) as reopened:
            self.assertEqual(depot_flags_message(reopened, 1, self.depot), b"\x08\x00\x10\x00\x10\x01\x10\x00")
            self.assertEqual(depot_flags_message(reopened, 2, self.depot), b"\x08\x00\x10\x00\x10\x00\x10\x00")
        self.assertEqual(self.deposit(), [(False, 1, 0, bag_before[1]), (True, 0, 1, kitbag_before[0])])
        self.assertEqual(self.deposit(), [])
        self.assertEqual(load_depot(self.database, 1), {0: bag_before[1], 1: kitbag_before[0]})
        self.assertEqual(load_bag(self.database, 1), {0: bag_before[0], 2: bag_before[2]})
        self.assertEqual(load_bag(self.database, 1, kitbag=True), {})
        self.assertEqual(load_depot(self.database, 2), {})
        self.assertEqual(load_bag(self.database, 2), foreign_bag)

    def test_malformed_flag_keeps_settings_and_disabled_group_stays_off(self):
        self.assertTrue(self.flag(1, True))
        for payload in (b"", b"\x08", b"\x08\x02\x10\x02", b"\x08\x02\x08\x01\x10\x00", b"\x08\x02\x10\x01\x18\x01"):
            with self.subTest(payload=payload):
                self.assertFalse(set_depot_flag(self.database, 1, self.depot, 10, payload))
        self.assertEqual(depot_flags_message(self.database, 1, self.depot), b"\x08\x00\x10\x00\x10\x01\x10\x00")
        self.assertTrue(self.flag(1, False))
        self.assertEqual(self.deposit(), [])

    def test_failed_second_transfer_restores_entire_batch(self):
        self.flag(1, True)
        before = (load_bag(self.database, 1), load_bag(self.database, 1, kitbag=True))
        self.database.execute("""
            CREATE TRIGGER reject_second_deposit BEFORE INSERT ON global_depot WHEN NEW.slot = 1
            BEGIN SELECT RAISE(IGNORE); END
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.deposit()
        self.assertEqual(load_depot(self.database, 1), {})
        self.assertEqual((load_bag(self.database, 1), load_bag(self.database, 1, kitbag=True)), before)

    def test_full_depot_preserves_selected_stacks_that_do_not_fit(self):
        self.flag(1, True)
        self.flag(2, True)
        knapsack = load_bag(self.database, 1, kitbag=True)
        self.assertEqual(len(self.deposit()), 2)
        self.assertEqual(load_bag(self.database, 1, kitbag=True), knapsack)
        self.assertEqual(self.deposit(), [])

    def test_depot_tables_provide_storage_groups_and_item_membership(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for table, content in {
            "CommonItem": "Id\tIsCanStorage\n5000\t1\n6000\t1\n6100\t1\n6200\t0\n",
            "NpcDialog": "Id\tOptionText1\n381\tOpen the Depot\n",
            "StorageItemGroup": "Id\tLevelLimit\n1\t1\n2\t10\n",
            "StorageItem": "Id\tGroupId\n5000\t1\n6000\t2\n6200\t1\n",
        }.items():
            (directory / f"{table}_JD.txt").write_text(content, encoding="utf-8")
        profile = depot_from_tables(directory, self.bag, npc_data_ids=())
        self.assertEqual(profile.group_levels, {1: 1, 2: 10})
        self.assertEqual(profile.item_groups, {5000: 1, 6000: 2})

    def test_existing_item_category_requires_permanent_stackable_matching_binding(self):
        depot = DepotProfile(3, self.depot.storable_items, {}, {1: 1}, {}, frozenset({5000, 6100}))
        with self.database:
            stack = add_items(self.database, 1, self.bag, 6100, 2)[3]
            self.database.execute("""
                INSERT INTO global_depot (guid, character_id, slot, item_id, bound, quantity)
                VALUES (101, 1, 0, 5000, 0, 3), (102, 1, 1, 6100, 1, 1), (103, 1, 2, 6000, 1, 1)
            """)
            self.assertTrue(set_depot_flag(self.database, 1, depot, 10, b"\x08\x00\x10\x01"))
            self.assertEqual(depot_flags_message(self.database, 1, depot), b"\x08\x01\x10\x00\x10\x00")
            self.database.execute("DELETE FROM global_depot WHERE guid = 103")
            self.assertEqual(move_quick_depot(self.database, 1, self.bag, depot, 10), [(False, 3, 2, stack)])
        self.assertIn(1, load_bag(self.database, 1))

    def test_native_dispatch_saves_flags_and_requires_depot_access_before_publishing_moves(self):
        """Verify depot preferences and publish only successful nearby transfers.

        A distant request and a malformed request leave the depot empty.
        A valid request near the NPC publishes both bag and depot changes.
        """

        def connect():
            """Open the handler's view of the existing depot database.

            Returns:
                A SQLite connection with named rows.
            """
            database = sqlite3.connect(self.path)
            database.row_factory = sqlite3.Row
            return database

        handler = object.__new__(GameHandler)
        handler.server = SimpleNamespace(
            depot=DepotProfile(
                2, self.depot.storable_items, {3419: 2}, self.depot.group_levels, self.depot.item_groups
            ),
            world=SimpleNamespace(connect=connect, transaction=partial(transaction, Accounts(self.path).engine)),
            bag=self.bag,
            kitbag_items={5000},
            auto_probe_role_id=None,
        )
        handler.account = SimpleNamespace(id="local")
        handler.role_id = 1
        handler.nonce = 123
        handler.scene_acknowledged = True
        handler.role_selection_pending = False
        handler.scene = SimpleNamespace(npcs=[SimpleNamespace(data_id=3419, position=(0, 0, 0))])
        handler.position = (3, 0, 0)
        handler.reply = Mock()
        handler.publish_bag_slots = Mock()
        handler.publish_depot_slot = Mock()
        with patch("pwm.game.global_game.owned_role", return_value={"level": 10}):
            depot = handler.server.depot
            for unavailable in (None, DepotProfile(2, self.depot.storable_items, {})):
                handler.server.depot = unavailable
                handler.dispatch(11579, transform(b"\x08\x01\x10\x01", handler.nonce))
                handler.dispatch(11541, b"")
            handler.reply.assert_not_called()
            handler.server.depot = depot
            handler.dispatch(11579, transform(b"\x08\x01\x10\x01", handler.nonce))
            handler.reply.assert_called_once_with(11057, b"\x08\x00\x10\x00\x10\x01\x10\x00")
            handler.dispatch(11541, b"")
            self.assertEqual(load_depot(self.database, 1), {})
            handler.position = (1, 0, 0)
            handler.dispatch(11541, transform(b"\x08\x01", handler.nonce))
            self.assertEqual(load_depot(self.database, 1), {})
            handler.publish_bag_slots.assert_not_called()
            handler.publish_depot_slot.assert_not_called()
            handler.dispatch(11541, b"")
        self.assertEqual({stack.item_id for stack in load_depot(self.database, 1).values()}, {5000})
        self.assertEqual(handler.publish_bag_slots.call_count, 2)
        self.assertEqual(handler.publish_depot_slot.call_count, 2)
