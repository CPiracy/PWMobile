"""Check equipment transfers and refinement requests."""

import sqlite3
import unittest
from contextlib import closing

from pwm.game.global_equipment import EQUIPMENT_PACK, EQUIPMENT_SCHEMA, move_equipment
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, EquipmentRule
from pwm.protocol.global_wire import integer
from pwm.game.lab_refinement import RefineRequest, refine_request


class EquipmentTransferTest(unittest.TestCase):

    def test_skipped_write_preserves_bag_and_equipment(self):
        """Keep both stacks if a write fails during replacement or unequip."""
        role = {"id": 1, "level": 1, "profession": 1}
        profile = BagProfile(2, {7: BagItem(1, False), 8: BagItem(1, True)},
                             {7: EquipmentRule(0, 0, 9, -1)})
        bag_row = (10, 1, 0, 7, 0, 1)
        equipment_row = (11, 1, 0, 8, 1, 1)
        cases = (
            (True, "DELETE", "global_bag"),
            (True, "DELETE", "global_equipment"),
            (True, "INSERT", "global_bag"),
            (True, "INSERT", "global_equipment"),
            (False, "DELETE", "global_equipment"),
            (False, "INSERT", "global_bag"),
        )
        for equip, operation, table in cases:
            with self.subTest(equip=equip, operation=operation, table=table), closing(
                sqlite3.connect(":memory:")
            ) as database:
                with database:
                    database.execute("PRAGMA foreign_keys=ON")
                    database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
                    database.execute("INSERT INTO global_roles VALUES (1)")
                    database.execute(BAG_SCHEMA)
                    database.execute(EQUIPMENT_SCHEMA)
                    database.execute("INSERT INTO global_bag VALUES (?, ?, ?, ?, ?, ?)", bag_row)
                    database.execute("INSERT INTO global_equipment VALUES (?, ?, ?, ?, ?, ?)", equipment_row)
                    database.execute(f"""
                        CREATE TRIGGER skip_write BEFORE {operation} ON {table}
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                guid = bag_row[0] if equip else equipment_row[0]
                change = None
                try:
                    with database:
                        database.execute("BEGIN IMMEDIATE")
                        change = move_equipment(database, profile, role, guid, equip=equip)
                except sqlite3.Error:
                    pass
                self.assertEqual(database.execute("SELECT * FROM global_bag").fetchall(), [bag_row])
                self.assertEqual(database.execute("SELECT * FROM global_equipment").fetchall(), [equipment_row])
                self.assertIsNone(change)


class RefinementRequestTest(unittest.TestCase):
    def test_native_auto_refine_accepts_no_blessing(self):
        """Decode the manual and automatic forms for an unblessed upgrade."""
        request = integer(1, EQUIPMENT_PACK) + integer(2, 1) + integer(3, 2) + integer(6, 0) + integer(7, -1)

        for blessing in (b"", integer(4, 0), integer(4, -1)):
            with self.subTest(blessing=blessing):
                self.assertEqual(refine_request(request + blessing), RefineRequest(EQUIPMENT_PACK, 1, 2, None))

    def test_native_auto_refine_still_rejects_an_actual_blessing(self):
        """Keep unimplemented blessing and delegation outside the authored route."""
        request = integer(1, EQUIPMENT_PACK) + integer(2, 1) + integer(3, 2) + integer(7, -1)

        for selection in (integer(4, 8), integer(5, 1), integer(6, 1)):
            with self.subTest(selection=selection):
                self.assertIsNone(refine_request(request + selection))
