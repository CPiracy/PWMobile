"""Verify feeding one pet in a multi-pet authored roster."""

import sqlite3
import unittest

from pwm.game.global_game import PRACTICE_TAME_SCHEMA
from pwm.game.global_inventory import BAG_SCHEMA
from pwm.game.global_pet_feeding import PracticePetFood, feed_owned_pet

ROLE_ID = 17
FOOD_ID = 7001
FOOD = PracticePetFood(group_id=72, item_id=FOOD_ID, increase=25, max_hunger=100)


class GlobalPetFeedingTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.database.execute(PRACTICE_TAME_SCHEMA)
        self.database.execute(BAG_SCHEMA)
        self.database.executescript("""
            INSERT INTO global_practice_tames (character_id, data_id, pet_guid, hunger, name) VALUES
                (17, 100, 8001, 10, 'Basil'), (17, 101, 8002, 60, 'Moss');
            INSERT INTO global_bag VALUES (9001, 17, 0, 7001, 1, 2);
        """)

    def tearDown(self):
        self.database.close()

    def test_feeding_targets_only_the_requested_pet_guid(self):
        result = feed_owned_pet(self.database, ROLE_ID, 10, FOOD, pet_guid=8001)

        self.assertEqual(result[1], 35)
        self.assertEqual(
            dict(
                self.database.execute(
                    "SELECT pet_guid, hunger FROM global_practice_tames WHERE character_id = ?", (ROLE_ID,)
                )
            ),
            {8001: 35, 8002: 60},
        )
        self.assertEqual(
            self.database.execute(
                "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = ?", (ROLE_ID, FOOD_ID)
            ).fetchone()[0],
            1,
        )

    def test_failed_satiety_write_rolls_back_bag_and_preserves_both_pets(self):
        self.database.executescript("""
            CREATE TRIGGER reject_pet_hunger BEFORE UPDATE OF hunger ON global_practice_tames
            WHEN NEW.pet_guid = 8001
            BEGIN
                SELECT RAISE(ABORT, 'synthetic write failure');
            END;
        """)

        with self.assertRaises(sqlite3.IntegrityError):
            with self.database:
                self.database.execute("BEGIN IMMEDIATE")
                feed_owned_pet(self.database, ROLE_ID, 10, FOOD, pet_guid=8001)

        self.assertEqual(
            dict(
                self.database.execute(
                    "SELECT pet_guid, hunger FROM global_practice_tames WHERE character_id = ?", (ROLE_ID,)
                )
            ),
            {8001: 10, 8002: 60},
        )
        self.assertEqual(
            self.database.execute(
                "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = ?", (ROLE_ID, FOOD_ID)
            ).fetchone()[0],
            2,
        )


if __name__ == "__main__":
    unittest.main()
