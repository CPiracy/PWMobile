"""Check role-specific mission gates for authored Fate Charm slots."""

from contextlib import closing
import sqlite3
import tempfile
import unittest

import global_fate_charms
import global_fate_presets
import global_missions
from global_inventory import parse_bag
from local_rules import RuleError


class FateDependentSlotTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = f"{self.temporary.name}/world.sqlite"
        self.database = sqlite3.connect(self.path)
        self.addCleanup(self.database.close)
        self.database.executescript("""
            CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY);
            CREATE TABLE global_bag (
                guid INTEGER PRIMARY KEY, character_id INTEGER NOT NULL,
                item_id INTEGER NOT NULL, quantity INTEGER NOT NULL
            );
        """)
        self.database.execute(global_missions.MISSION_SCHEMA)
        self.database.execute(global_fate_presets.SCHEMA)
        global_fate_presets.create_slot_schema(self.database)
        global_fate_presets.create_upgrade_schema(self.database)
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((11,), (22,)))
        self.database.executemany("INSERT INTO global_bag VALUES (?, ?, ?, 1)",
                                  ((101, 11, 9001), (102, 11, 9001), (201, 22, 9001)))
        self.database.commit()
        self.profile = global_fate_charms.CharmProfile.parse({
            "slots": {"1": [9001], "2": [9001]},
            "slot_missions": {"2": 7001},
            "strength": 3,
            "resonance_strength": 5,
            "upgrade": {"item_id": 9002, "quantity": 1, "strength": 7},
        }, parse_bag({"slots": 3, "items": {
            "9001": {"max_stack": 1, "bound": True},
            "9002": {"max_stack": 2, "bound": True},
        }}))

    def test_gate_is_role_specific_and_persists_across_preset_changes_and_relogin(self):
        with self.database:
            base = self.profile.state(self.database, 11, {"action": "equip", "slot": 1,
                                                           "preset": 0, "guid": 102})
            self.assertEqual(base["slots"], {1: 102})
            self.assertEqual(base["strength_bonus"], 3)
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 11, {"action": "equip", "slot": 2,
                                                       "preset": 0, "guid": 101})
            self.database.execute("INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 7001, ?)",
                                  (11, global_missions.COMPLETED))
            self.assertEqual(self.profile.state(self.database, 11)["strength_bonus"], 3)
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 11, {"action": "equip", "slot": 2,
                                                       "preset": 0, "guid": 101})
            self.assertEqual(self.profile.state(self.database, 22)["slots"], {})
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 22, {"action": "equip", "slot": 2,
                                                       "preset": 0, "guid": 201})
            self.database.execute("UPDATE global_missions SET stage = ? WHERE character_id = 11 AND mission_id = 7001",
                                  (global_missions.TURNED_IN,))
            equipped = self.profile.state(self.database, 11, {"action": "equip", "slot": 2,
                                                                "preset": 0, "guid": 101})
            self.assertEqual(equipped["slots"], {1: 102, 2: 101})
            self.assertEqual(equipped["strength_bonus"], 11)
            global_fate_presets.snapshot(self.database, 11, selected=1)
            global_fate_presets.update_slot(self.database, 11, 1, 2, 101,
                                             allowed_slots=self.profile.available_slots(self.database, 11))
            self.assertEqual(self.profile.state(self.database, 11)["slots"], {2: 101})
            self.assertEqual(self.profile.state(self.database, 22)["slots"], {})

        self.database.close()
        with closing(sqlite3.connect(self.path)) as reopened:
            self.assertEqual(self.profile.state(reopened, 11), {
                "preset": 1, "slots": {2: 101}, "upgraded": [], "strength_bonus": 3,
            })
            global_fate_presets.snapshot(reopened, 11, selected=0)
            self.assertEqual(self.profile.state(reopened, 11)["slots"], {1: 102, 2: 101})
            self.assertEqual(self.profile.state(reopened, 22)["slots"], {})


if __name__ == "__main__":
    unittest.main()
