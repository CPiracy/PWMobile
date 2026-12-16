"""Check role-specific mission gates for authored Fate Charm slots."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace

from pwm.game import global_fate_charms, global_fate_presets, global_missions
from pwm.game.global_inventory import BAG_SCHEMA, parse_bag
from pwm.game.local_rules import RuleError


class FateDependentSlotTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = f"{self.temporary.name}/world.sqlite"
        self.database = sqlite3.connect(self.path)
        self.addCleanup(self.database.close)
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.execute(BAG_SCHEMA)
        self.database.execute(global_missions.MISSION_SCHEMA)
        self.database.execute(global_fate_presets.SCHEMA)
        global_fate_presets.create_slot_schema(self.database)
        global_fate_presets.create_upgrade_schema(self.database)
        self.database.executemany("INSERT INTO global_roles VALUES (?)", ((11,), (22,)))
        self.database.executemany(
            """
            INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity) VALUES (?, ?, ?, 9001, 1, 1)
        """,
            ((101, 11, 0), (102, 11, 1), (201, 22, 0)),
        )
        self.database.commit()
        self.profile = global_fate_charms.CharmProfile.parse(
            {
                "slots": {"1": [9001], "2": [9001]},
                "slot_missions": {"2": 7001},
                "strength": 3,
                "resonance_strength": 5,
                "upgrade": {"item_id": 9002, "quantity": 1, "strength": 7},
            },
            parse_bag(
                {
                    "slots": 3,
                    "items": {
                        "9001": {"max_stack": 1, "bound": True},
                        "9002": {"max_stack": 2, "bound": True},
                    },
                }
            ),
        )

    def test_companions_are_exclusive_to_one_position_and_rechecked_after_profile_changes(self):
        """Keep ordinary bonuses separate from companion deployment and mutation rates."""
        self.database.execute(global_fate_charms.DEPLOYMENT_SCHEMA)
        config = {
            "slots": {"1": [9001], "2": [9001], "3": [9001]},
            "slot_companions": {"2": 1, "3": 3},
            "companion_rates": {"9201": 30, "9202": 80},
            "strength": 10,
            "resonance_strength": 10,
            "upgrade": {"item_id": 9002, "quantity": 1, "strength": 5},
        }
        bag = parse_bag(
            {"slots": 3, "items": {"9001": {"max_stack": 1, "bound": True}, "9002": {"max_stack": 2, "bound": True}}}
        )
        missions = {9201: 7001, 9202: 7001}
        profile = global_fate_charms.CharmProfile.parse(config, bag, missions)
        for settings in (
            {"slot_companions": {"2": 4}},
            {"slot_companions": {}},
            {"companion_rates": {"9203": 30}},
            {"companion_rates": {"9201": True}},
            {"companion_rates": {"9201": 101}},
            {"companion_rates": {}},
        ):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                global_fate_charms.CharmProfile.parse(config | settings, bag, missions)
        self.database.execute(
            "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (11, 7001, ?)",
            (global_missions.TURNED_IN,),
        )
        deploy = {"action": "deploy", "position": 1, "guid": 9201}
        equip = {"action": "equip", "slot": 2, "guid": 101, "preset": 0}
        for change in (
            equip,
            deploy | {"position": 2},
            deploy | {"position": True},
            deploy | {"guid": 9203},
            deploy | {"guid": True},
        ):
            with self.subTest(change=change), self.assertRaises(RuleError):
                profile.state(self.database, 11, change)
        with self.assertRaises(RuleError):
            profile.state(self.database, 22, deploy)
        profile.state(self.database, 11, deploy)
        with self.assertRaises(RuleError):
            profile.state(self.database, 11, deploy | {"position": 3})
        self.assertEqual(profile.state(self.database, 11, equip)["strength_bonus"], 6)
        replacement = deploy | {"guid": 9202}
        self.assertEqual(profile.state(self.database, 11, replacement)["strength_bonus"], 16)
        changed = global_fate_charms.CharmProfile.parse(config, bag, missions | {9202: 7002})
        self.assertEqual(changed.state(self.database, 11)["strength_bonus"], 0)
        self.assertEqual(profile.state(self.database, 11, deploy | {"guid": None})["slots"], {})
        self.assertEqual(profile.state(self.database, 11, deploy)["slots"], {2: 101})

    def test_gate_is_role_specific_and_persists_across_preset_changes_and_relogin(self):
        with self.database:
            base = self.profile.state(self.database, 11, {"action": "equip", "slot": 1, "preset": 0, "guid": 102})
            self.assertEqual(base["slots"], {1: 102})
            self.assertEqual(base["strength_bonus"], 3)
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 11, {"action": "equip", "slot": 2, "preset": 0, "guid": 101})
            self.database.execute(
                "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 7001, ?)",
                (11, global_missions.COMPLETED),
            )
            self.assertEqual(self.profile.state(self.database, 11)["strength_bonus"], 3)
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 11, {"action": "equip", "slot": 2, "preset": 0, "guid": 101})
            self.assertEqual(self.profile.state(self.database, 22)["slots"], {})
            with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                self.profile.state(self.database, 22, {"action": "equip", "slot": 2, "preset": 0, "guid": 201})
            self.database.execute(
                "UPDATE global_missions SET stage = ? WHERE character_id = 11 AND mission_id = 7001",
                (global_missions.TURNED_IN,),
            )
            equipped = self.profile.state(self.database, 11, {"action": "equip", "slot": 2, "preset": 0, "guid": 101})
            self.assertEqual(equipped["slots"], {1: 102, 2: 101})
            self.assertEqual(equipped["strength_bonus"], 11)
            global_fate_presets.snapshot(self.database, 11, selected=1)
            global_fate_presets.update_slot(
                self.database, 11, 1, 2, 101, allowed_slots=self.profile.available_slots(self.database, 11)
            )
            self.assertEqual(self.profile.state(self.database, 11)["slots"], {2: 101})
            self.assertEqual(self.profile.state(self.database, 22)["slots"], {})

        self.database.close()
        with closing(sqlite3.connect(self.path)) as reopened:
            self.assertEqual(
                self.profile.state(reopened, 11),
                {
                    "preset": 1,
                    "slots": {2: 101},
                    "upgraded": [],
                    "strength_bonus": 3,
                },
            )
            global_fate_presets.snapshot(reopened, 11, selected=0)
            self.assertEqual(self.profile.state(reopened, 11)["slots"], {1: 102, 2: 101})
            self.assertEqual(self.profile.state(reopened, 22)["slots"], {})

    def test_new_slot_gate_can_clear_and_move_a_saved_item_without_losing_its_rank(self):
        old_profile = replace(self.profile, slot_missions={})
        with self.database:
            equipped = old_profile.state(
                self.database,
                11,
                {
                    "action": "equip",
                    "slot": 2,
                    "preset": 0,
                    "guid": 101,
                },
            )
            self.assertEqual(equipped["slots"], {2: 101})
            self.database.execute("INSERT INTO global_fate_item_upgrades (guid, rank) VALUES (101, 1)")

        self.database.close()
        with closing(sqlite3.connect(self.path)) as reopened:
            gated = self.profile.state(reopened, 11)
            self.assertEqual(gated["slots"], {})
            self.assertEqual(gated["strength_bonus"], 0)
            with reopened:
                with self.assertRaisesRegex(RuleError, "fate_slot_unavailable"):
                    self.profile.state(
                        reopened,
                        11,
                        {
                            "action": "equip",
                            "slot": 1,
                            "preset": 0,
                            "guid": 101,
                        },
                    )
            with reopened:
                removed = self.profile.state(
                    reopened,
                    11,
                    {
                        "action": "remove",
                        "slot": 2,
                        "preset": 0,
                    },
                )
            self.assertEqual(removed["slots"], {})
            with reopened:
                moved = self.profile.state(
                    reopened,
                    11,
                    {
                        "action": "equip",
                        "slot": 1,
                        "preset": 0,
                        "guid": 101,
                    },
                )
            self.assertEqual(moved["slots"], {1: 101})
            self.assertEqual(moved["upgraded"], [101])
            self.assertEqual(moved["strength_bonus"], 10)
            self.assertEqual(
                reopened.execute(
                    "SELECT preset_id, slot_id, guid FROM global_fate_preset_slots WHERE character_id = 11",
                ).fetchall(),
                [(0, 1, 101)],
            )
            self.assertEqual(
                reopened.execute(
                    "SELECT guid, rank FROM global_fate_item_upgrades WHERE guid = 101",
                ).fetchone(),
                (101, 1),
            )

    def test_upgrade_uses_the_selected_preset_and_recalculates_bonus_after_switch(self):
        """Only upgrade the active preset's charm and restore each set's bonus."""
        self.database.execute("""
            INSERT INTO global_bag (guid, character_id, item_id, quantity, slot, bound)
            VALUES (103, 11, 9002, 2, 2, 1)
        """)

        with self.database:
            first = self.profile.state(
                self.database,
                11,
                {
                    "action": "equip",
                    "slot": 1,
                    "preset": 0,
                    "guid": 101,
                },
            )
            self.assertEqual((first["slots"], first["strength_bonus"]), ({1: 101}, 3))

            global_fate_presets.snapshot(self.database, 11, selected=1)
            second = self.profile.state(
                self.database,
                11,
                {
                    "action": "equip",
                    "slot": 1,
                    "preset": 1,
                    "guid": 102,
                },
            )
            self.assertEqual((second["slots"], second["strength_bonus"]), ({1: 102}, 3))

            with self.assertRaisesRegex(RuleError, "fate_upgrade_unavailable"):
                self.profile.state(self.database, 11, {"action": "upgrade", "guid": 101})
            self.assertEqual(
                self.database.execute(
                    "SELECT quantity FROM global_bag WHERE guid = 103",
                ).fetchone()[0],
                2,
            )
            self.assertIsNone(
                self.database.execute(
                    "SELECT rank FROM global_fate_item_upgrades WHERE guid = 101",
                ).fetchone()
            )

            upgraded = self.profile.state(self.database, 11, {"action": "upgrade", "guid": 102})
            self.assertEqual((upgraded["upgraded"], upgraded["strength_bonus"]), ([102], 10))
            self.assertEqual(
                self.database.execute(
                    "SELECT quantity FROM global_bag WHERE guid = 103",
                ).fetchone()[0],
                1,
            )

            global_fate_presets.snapshot(self.database, 11, selected=0)
            restored = self.profile.state(self.database, 11)
            self.assertEqual((restored["slots"], restored["upgraded"], restored["strength_bonus"]), ({1: 101}, [], 3))
            self.assertEqual(
                self.database.execute(
                    "SELECT rank FROM global_fate_item_upgrades WHERE guid = 102",
                ).fetchone()[0],
                1,
            )

    def test_slot_changes_require_a_saved_result_and_allow_retry(self):
        equip = {"action": "equip", "slot": 1, "preset": 0, "guid": 101}
        remove = {"action": "remove", "slot": 1, "preset": 0}
        for operation, change, expected in (
            ("INSERT", equip, {1: 101}),
            ("UPDATE", equip | {"guid": 102}, {1: 102}),
            ("DELETE", remove, {}),
        ):
            before = self.profile.state(self.database, 11)
            self.database.execute(f"""
                CREATE TRIGGER skip_change BEFORE {operation} ON global_fate_preset_slots
                BEGIN SELECT RAISE(IGNORE); END
            """)
            with self.assertRaises(sqlite3.IntegrityError), self.database:
                self.profile.state(self.database, 11, change)
            self.assertEqual(self.profile.state(self.database, 11), before)
            self.database.execute("DROP TRIGGER skip_change")
            with self.database:
                saved = self.profile.state(self.database, 11, change)
            self.assertEqual(saved["slots"], expected)
        self.assertEqual(self.profile.state(self.database, 11, remove)["slots"], {})

    def test_slot_indices_outside_sqlite_contract_are_rejected(self):
        for slot_id in (-1, 2**31, True):
            with self.subTest(slot_id=slot_id):
                self.assertFalse(
                    global_fate_presets.update_slot(
                        self.database,
                        11,
                        0,
                        slot_id,
                        None,
                        allowed_slots=self.profile.available_slots(self.database, 11),
                    )
                )


if __name__ == "__main__":
    unittest.main()
