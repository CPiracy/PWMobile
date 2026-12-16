"""Preserve refinement ranks across migration, equipment moves and aborted updates."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db import refinement
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game.global_equipment import EQUIPMENT_SCHEMA
from pwm.game.global_inventory import BAG_SCHEMA
from pwm.game.lab_refinement import create_refinement_schema, refinement_levels


def test_marker_migration_and_rollback(tmp_path):
    """Read both packs with one snapshot and reject a stale rank change."""
    path = tmp_path / "store.db"
    engine = Accounts(path).engine
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1), (2)")
        db.execute(BAG_SCHEMA)
        db.execute(EQUIPMENT_SCHEMA)
        db.execute("INSERT INTO global_bag VALUES (11,1,1,90,1,1),(12,1,2,90,1,1),(13,2,3,90,1,1)")
        db.execute("INSERT INTO global_equipment VALUES (14,1,1,90,1,1)")
        db.execute("CREATE TABLE lab_item_refinements (guid INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO lab_item_refinements VALUES (11),(13),(14)")
        create_refinement_schema(db)
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        assert refinement_levels(db, 1, 90) == {11: 1, 14: 1}
        refinement.save_next_level(db, 11, 1)
        refinement.save_next_level(db, 11, 1)
    with transaction(engine, write=True) as db:
        assert refinement_levels(db, 1, 90) == {11: 1, 14: 1}
        refinement.save_next_level(db, 11, 1)
        refinement.move_rank(db, 11, 12)
    with closing(sqlite3.connect(path)) as db:
        assert refinement_levels(db, 1, 90) == {12: 2, 14: 1}
        assert refinement_levels(db, 2, 90) == {13: 1}
