"""Exercise wardrobe identity, visibility and dye in one unmodified ORM session."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_costumes as wardrobe


def test_costumes_preserve_ownership_dye_and_visibility_until_commit(tmp_path):
    """Keep the original outfit and color if the selected visibility change fails."""
    engine = Accounts(tmp_path / "wardrobe.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession, sex)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(7, 4, 0), (8, 4, 1)")
        for schema in (
            wardrobe.COSTUME_SCHEMA,
            wardrobe.COSTUME_SELECTION_SCHEMA,
            wardrobe.COSTUME_HIDDEN_SCHEMA,
            wardrobe.COSTUME_DYE_SCHEMA,
        ):
            connection.exec_driver_sql(schema)
        fashion = wardrobe.CHARMING_YOUTH
        assert wardrobe.unlock_costume(db, 7, fashion)
        assert not wardrobe.unlock_costume(db, 7, fashion)
        assert wardrobe.equip_costume(db, 8, fashion) is None
        assert wardrobe.equip_costume(db, 7, fashion)
        assert wardrobe.toggle_costume(db, 7) == (fashion, False)
        assert wardrobe.can_dye(db, 7, fashion)
        color = wardrobe.CHARMING_YOUTH_BLACK_MAIN
        wardrobe.save_dye(db, 7, fashion, color)
        assert not wardrobe.can_dye(db, 7, fashion)
        assert wardrobe.charming_youth_charm(db, 7) == 84
        assert wardrobe.charming_youth_charm(db, 8) == 0
        connection.exec_driver_sql(
            "CREATE TRIGGER ignore_visibility BEFORE DELETE ON global_costume_hidden BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), Session(engine) as db, db.begin():
        assert wardrobe.unlock_costume(db, 7, fashion + 1)
        wardrobe.toggle_costume(db, 7)
    with Session(engine) as db, db.begin():
        assert wardrobe.load_costumes(db, 7) == ({fashion: color}, fashion, False)
        assert wardrobe.load_costumes(db, 8) == ({}, -1, False)
