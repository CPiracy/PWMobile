"""Check skill books stay attached to each owned practice pet."""

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from pwm.game.global_game import PRACTICE_TAME_SCHEMA
from pwm.game.global_inventory import BAG_SCHEMA
from pwm.game.local_campaign import CONTENT, learn_practice_pet_skill, practice_pet_skill_view
from pwm.game.local_rules import RuleError

OWNER_ID = 41
PET_A = 930102
PET_B = 930103
BOOK_A = 930201
BOOK_B = 930202


class LocalMultiPetSkillsTest(unittest.TestCase):
    def database(self, pets):
        database = sqlite3.connect(":memory:")
        database.row_factory = sqlite3.Row
        database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (?)", (OWNER_ID,))
        database.executescript(BAG_SCHEMA)
        database.executescript(PRACTICE_TAME_SCHEMA)
        database.executemany(
            """
            INSERT INTO global_practice_tames (character_id, data_id, pet_guid, name)
            VALUES (?, ?, ?, ?)
        """,
            [(OWNER_ID, data_id, guid, name) for data_id, guid, name in pets],
        )
        database.executemany(
            """
            INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
            VALUES (?, ?, ?, 1, 1)
        """,
            [(OWNER_ID, index, book_id) for index, book_id in enumerate((BOOK_A, BOOK_B))],
        )
        return database

    def test_books_and_skill_views_are_scoped_to_the_role_and_pet_type(self):
        profile = {
            str(BOOK_A): {"item_id": BOOK_A, "pet_data_id": PET_A, "skill_id": "sprout-sense", "slot": "forage"},
            str(BOOK_B): {"item_id": BOOK_B, "pet_data_id": PET_B, "skill_id": "shoal-sense", "slot": "forage"},
        }
        with (
            patch.dict(CONTENT, {"practice_pet_skill_books": profile}),
            closing(
                self.database(
                    [
                        (PET_A, 501, "Sproutfin"),
                        (PET_B, 502, "Shoalfin"),
                    ]
                )
            ) as database,
        ):
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID, PET_A),
                {
                    "data_id": PET_A,
                    "name": "Sproutfin",
                    "skill": None,
                },
            )
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID, PET_B),
                {
                    "data_id": PET_B,
                    "name": "Shoalfin",
                    "skill": None,
                },
            )
            self.assertEqual(practice_pet_skill_view(database, OWNER_ID)["data_id"], PET_A)
            database.execute(
                """
                UPDATE global_practice_tames SET battle_selected = 1
                WHERE character_id = ? AND data_id = ?
            """,
                (OWNER_ID, PET_B),
            )
            self.assertEqual(practice_pet_skill_view(database, OWNER_ID)["data_id"], PET_B)

            learned_a, _ = learn_practice_pet_skill(database, OWNER_ID, str(BOOK_A))
            learned_b, _ = learn_practice_pet_skill(database, OWNER_ID, str(BOOK_B))

            self.assertEqual(learned_a["data_id"], PET_A)
            self.assertEqual(learned_b["data_id"], PET_B)
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID, PET_A)["skill"], {"id": "sprout-sense", "slot": "forage"}
            )
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID, PET_B)["skill"], {"id": "shoal-sense", "slot": "forage"}
            )
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID)["skill"], {"id": "shoal-sense", "slot": "forage"}
            )
            database.execute(
                """
                UPDATE global_practice_tames SET battle_selected = 0
                WHERE character_id = ? AND data_id = ?
            """,
                (OWNER_ID, PET_B),
            )
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID)["skill"], {"id": "sprout-sense", "slot": "forage"}
            )
            skills = database.execute("SELECT data_id, skill_id FROM global_practice_tames ORDER BY data_id").fetchall()
            self.assertEqual([tuple(skill) for skill in skills], [(PET_A, "sprout-sense"), (PET_B, "shoal-sense")])
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM global_bag WHERE character_id = ?", (OWNER_ID,)).fetchone()[0], 0
            )

    def test_book_for_an_unowned_pet_type_keeps_the_compatibility_error(self):
        profile = {str(BOOK_B): {"item_id": BOOK_B, "pet_data_id": PET_B, "skill_id": "shoal-sense", "slot": "forage"}}
        with (
            patch.dict(CONTENT, {"practice_pet_skill_books": profile}),
            closing(
                self.database(
                    [
                        (PET_A, 501, "Sproutfin"),
                    ]
                )
            ) as database,
        ):
            with self.assertRaises(RuleError) as raised:
                learn_practice_pet_skill(database, OWNER_ID, str(BOOK_B))
            self.assertEqual(str(raised.exception), "companion_book_incompatible")
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM global_bag WHERE character_id = ?", (OWNER_ID,)).fetchone()[0], 2
            )

    def test_single_pet_role_keeps_the_legacy_view_shape(self):
        profile = {str(BOOK_A): {"item_id": BOOK_A, "pet_data_id": PET_A, "skill_id": "sprout-sense", "slot": "forage"}}
        with (
            patch.dict(CONTENT, {"practice_pet_skill_books": profile}),
            closing(
                self.database(
                    [
                        (PET_A, 501, "Sproutfin"),
                    ]
                )
            ) as database,
        ):
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID),
                {
                    "data_id": PET_A,
                    "name": "Sproutfin",
                    "skill": None,
                },
            )
            learn_practice_pet_skill(database, OWNER_ID, str(BOOK_A))
            self.assertEqual(
                practice_pet_skill_view(database, OWNER_ID),
                {
                    "data_id": PET_A,
                    "name": "Sproutfin",
                    "skill": {"id": "sprout-sense", "slot": "forage"},
                },
            )


if __name__ == "__main__":
    unittest.main()
