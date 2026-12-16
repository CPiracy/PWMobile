"""Check that Fate item rank survives a personal Depot round trip."""

import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing

from pwm.game import global_fate_charms, global_fate_presets
from pwm.game.global_depot import (
    ACCOUNT_STORAGE_SCHEMA,
    DEPOT_SCHEMA,
    DepotProfile,
    load_depot,
    load_shared_storage,
    move_depot,
    move_shared_storage,
)
from pwm.game.global_inventory import BAG_SCHEMA, add_items, load_bag, parse_bag


def prepare_database(path):
    database = sqlite3.connect(path)
    database.execute("PRAGMA foreign_keys = ON")
    database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
    database.execute(BAG_SCHEMA)
    database.execute(DEPOT_SCHEMA)
    database.execute(ACCOUNT_STORAGE_SCHEMA)
    database.execute(global_fate_presets.SCHEMA)
    global_fate_presets.create_slot_schema(database)
    global_fate_presets.create_upgrade_schema(database)
    database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
    bag = parse_bag(
        {
            "slots": 10,
            "items": {
                "9001": {"max_stack": 1, "bound": False},
                "9002": {"max_stack": 1, "bound": True},
            },
        }
    )
    with database:
        item = add_items(database, 1, bag, 9001, 1)[0]
        add_items(database, 1, bag, 9002, 1)
    depot = DepotProfile(3, frozenset({9001}), {})
    profile = global_fate_charms.CharmProfile.parse(
        {
            "slots": {"1": [9001], "2": [9001]},
            "strength": 3,
            "resonance_strength": 1,
            "upgrade": {"item_id": 9002, "quantity": 1, "strength": 7},
        },
        bag,
    )
    return database, bag, depot, profile, item.guid


class FateDepotTest(unittest.TestCase):
    def test_depot_round_trip_preserves_rank_without_restoring_equipment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/world.sqlite"
            database, bag, depot, profile, guid = prepare_database(path)

            with database:
                profile.state(
                    database,
                    1,
                    {
                        "action": "equip",
                        "slot": 1,
                        "preset": 0,
                        "guid": guid,
                    },
                )
                upgraded = profile.state(database, 1, {"action": "upgrade", "guid": guid})
            self.assertEqual((upgraded["upgraded"], upgraded["strength_bonus"]), ([guid], 10))

            with database:
                self.assertIsNotNone(move_depot(database, 1, bag, depot, guid, deposit=True))
            self.assertEqual(load_depot(database, 1)[0].guid, guid)
            self.assertEqual(profile.state(database, 1)["strength_bonus"], 0)
            database.close()

            with closing(sqlite3.connect(path)) as reopened:
                self.assertEqual(load_depot(reopened, 1)[0].guid, guid)
                with reopened:
                    self.assertIsNotNone(move_depot(reopened, 1, bag, depot, guid, deposit=False))
                self.assertEqual(load_bag(reopened, 1)[0].guid, guid)
                self.assertEqual(profile.state(reopened, 1)["slots"], {})
                self.assertEqual(profile.state(reopened, 1)["strength_bonus"], 0)

                with reopened:
                    restored = profile.state(
                        reopened,
                        1,
                        {
                            "action": "equip",
                            "slot": 1,
                            "preset": 0,
                            "guid": guid,
                        },
                    )
                self.assertEqual(restored["slots"], {1: guid})
                self.assertEqual(restored["upgraded"], [guid])
                self.assertEqual(restored["strength_bonus"], 10)

    def test_account_storage_transfer_preserves_rank_without_transferring_the_preset(self):
        with ExitStack() as stack:
            directory = stack.enter_context(tempfile.TemporaryDirectory())
            database, bag, _, profile, guid = prepare_database(f"{directory}/world.sqlite")
            stack.callback(database.close)
            with database:
                profile.state(database, 1, {"action": "equip", "slot": 1, "preset": 0, "guid": guid})
                profile.state(database, 1, {"action": "upgrade", "guid": guid})
                self.assertIsNotNone(move_shared_storage(database, "account", 1, bag, 3, guid, deposit=True))

            self.assertEqual(load_shared_storage(database, "account")[0].guid, guid)
            self.assertEqual(profile.state(database, 1)["slots"], {})
            self.assertEqual(
                database.execute(
                    "SELECT 1 FROM global_fate_preset_slots WHERE character_id = 1 AND guid = ?",
                    (guid,),
                ).fetchone(),
                None,
            )

            with database:
                self.assertIsNotNone(move_shared_storage(database, "account", 2, bag, 3, guid, deposit=False))
            self.assertEqual(load_bag(database, 2)[0].guid, guid)
            self.assertEqual(profile.state(database, 2)["slots"], {})
            self.assertEqual(profile.state(database, 2)["strength_bonus"], 0)
            self.assertEqual(profile.state(database, 2)["upgraded"], [])
            self.assertEqual(
                database.execute(
                    "SELECT rank FROM global_fate_item_upgrades WHERE guid = ?",
                    (guid,),
                ).fetchone(),
                (1,),
            )

            with database:
                equipped = profile.state(
                    database,
                    2,
                    {
                        "action": "equip",
                        "slot": 1,
                        "preset": 0,
                        "guid": guid,
                    },
                )
            self.assertEqual(equipped["slots"], {1: guid})
            self.assertEqual(equipped["upgraded"], [guid])
            self.assertEqual(equipped["strength_bonus"], 10)
            self.assertEqual(profile.state(database, 1)["strength_bonus"], 0)


if __name__ == "__main__":
    unittest.main()
