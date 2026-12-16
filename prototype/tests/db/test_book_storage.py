"""Upgrade a legacy book and protect its health adjustment against replay."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_sacred_books as books
from pwm.game import global_study_bag as study
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, Stack


def test_reconcile_legacy_book_rank_without_double_health_or_spending(tmp_path):
    """Raise the health limit once, refuse an unowned selection and undo an ignored write."""
    engine = Accounts(tmp_path / "books.db").engine
    book = books.SacredBook(8000, 4, max_hp_bonus=23)
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY, profession INTEGER)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(5, 4), (7, 4)")
        connection.exec_driver_sql(
            "CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, hp INTEGER, max_hp INTEGER)"
        )
        connection.exec_driver_sql("INSERT INTO global_role_stats VALUES(5, 76, 80)")
        connection.exec_driver_sql(
            "CREATE TABLE global_sacred_books(character_id, book_id, PRIMARY KEY(character_id, book_id))"
        )
        connection.exec_driver_sql("INSERT INTO global_sacred_books VALUES(5, 1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql("INSERT INTO global_bag VALUES(412, 7, 1, 8000, 1, 1)")
        books.initialize_books(db, {1: book}, first_slot=True)
        assert not books.set_first_slot(db, 7, 1)
        assert books.activate_book(db, 7, 1, book)
        assert not books.activate_book(db, 7, 1, book)
        assert books.set_first_slot(db, 5, 1)
        assert books.resolve_equip_bonuses(db, 5) == (7, 53)
        assert books.active_books(db, 5, {1: book}) == ((1, 1),)
        connection.exec_driver_sql(
            "CREATE TRIGGER skip_bonus BEFORE UPDATE OF applied_max_hp ON global_sacred_books BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), Session(engine) as db, db.begin():
        stronger = books.SacredBook(8000, 4, max_hp_bonus=30)
        books.apply_master_health(db, 5, 1, stronger, 1)
    with Session(engine) as db, db.begin():
        books.initialize_books(db, {1: book}, first_slot=True)
        row = db.connection().exec_driver_sql("SELECT hp, max_hp FROM global_role_stats").one()
        assert tuple(row) == (76, 103)


def test_study_stack_respects_quantity_cap_on_repeated_deposits(tmp_path):
    """Debit only the matching material quantity credited to study storage."""
    engine = Accounts(tmp_path / "study.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(7)")
        connection.exec_driver_sql(study.SCHEMA)
        role = {"id": 7, "level": 99}
        item = BagItem(99999, True, min_level=1, max_level=999)
        first = Stack(9500, 10, True, 99998)
        second = Stack(9500, 11, True, 10)
        assert study.store(db, role, item, first) == 99998
        assert study.store(db, role, item, second) == 1
        assert study.store(db, role, item, second) == 0
        assert list(study.StudyBag.FromString(study.snapshot(db, 7)).quantities) == [99999]
