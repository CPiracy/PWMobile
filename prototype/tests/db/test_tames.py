"""Exercise pet ownership in one caller-owned SQLAlchemy session."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db import tames
from pwm.db.accounts import Accounts, Character
from pwm.db.roles import ROLE_SCHEMA, STATS_SCHEMA, Role
from pwm.db.transaction import transaction


def test_pet_identity_and_selection_follow_the_callers_transaction(tmp_path):
    """Keep the original pet's GUID and restore the active pet on rollback."""
    with LocalWorldServer(tmp_path / "pets.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            connection = database.connection()
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            for ddl in (ROLE_SCHEMA, STATS_SCHEMA, tames.SCHEMA):
                connection.exec_driver_sql(ddl)
            database.add(Character(id=1, name="Aster", name_key="aster", account_id="alex"))
            database.flush()
            database.add(Role(character_id=1, sex=1, profession=1, hair=1, face=1, body=1, x=0, y=0, z=0))
            database.flush()
            assert not tames.grant(database, "other", 1, 73, "Basil")
            assert tames.grant(database, "alex", 1, 73, "Basil")
            assert not tames.grant(database, "alex", 1, 73, "Basil")
            tames.select_pet(database, 1, 1, 1)
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            assert tames.grant(database, "alex", 1, 51, "Moss")
            guid = (1 << 32) | 51
            tames.select_pet(database, 1, guid, 2)
            tames.feed(database, 1, guid, 65)
            assert not tames.roster(database, "other", 1)
            pets = tames.roster(database, "alex", 1)
            assert [(pet["pet_guid"], pet["battle_selected"], pet["hunger"]) for pet in pets] == [
                (1, 0, 0),
                (guid, 1, 65),
            ]
            database.rollback()
            (first,) = tames.roster(database, "alex", 1)
            assert first["pet_guid"] == 1 and first["battle_selected"] == 1


def test_migrate_one_pet_without_losing_hunger_or_equipped_skills(tmp_path):
    """The first roster keeps the role GUID and remains stable through the next startup."""
    engine = Accounts(tmp_path / "legacy.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(98)")
        connection.exec_driver_sql(
            "CREATE TABLE global_practice_tames("
            "character_id INTEGER PRIMARY KEY, data_id, name, hunger, skill_id, skill_slot)"
        )
        connection.exec_driver_sql("INSERT INTO global_practice_tames VALUES(98,73,'Vale',7,'wind','active')")
        tames.initialize(db)
        tames.initialize(db)
    with Session(engine) as db:
        row = (
            db.connection()
            .exec_driver_sql(
                "SELECT name, hunger, battle_selected, skill_id, skill_slot, pet_guid FROM global_practice_tames"
            )
            .one()
        )
        assert row == ("Vale", 7, 0, "wind", "active", 98)


def test_failed_legacy_copy_preserves_original_pet(tmp_path):
    """Restore the old pet layout when the new hunger constraint rejects a row."""
    engine = Accounts(tmp_path / "legacy.db").engine
    ddl = (
        "CREATE TABLE global_practice_tames(character_id INTEGER PRIMARY KEY, "
        "data_id, name, hunger, battle_selected, skill_id, skill_slot)"
    )
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(98)")
        connection.exec_driver_sql(ddl)
        connection.exec_driver_sql("INSERT INTO global_practice_tames VALUES(98,73,'Vale',-1,0,'wind','active')")
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        tames.initialize(db)
    with transaction(engine, write=True) as db:
        connection = db.connection()
        stored = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_schema WHERE name = 'global_practice_tames'"
        ).scalar_one()
        assert stored == ddl
        assert connection.exec_driver_sql("SELECT * FROM global_practice_tames").one() == (
            98,
            73,
            "Vale",
            -1,
            0,
            "wind",
            "active",
        )
        assert connection.exec_driver_sql("SELECT name FROM sqlite_schema WHERE name = 'single_tames'").first() is None
        connection.exec_driver_sql("UPDATE global_practice_tames SET hunger = 7")
        tames.initialize(db)
        assert connection.exec_driver_sql("SELECT hunger, pet_guid FROM global_practice_tames").one() == (7, 98)
