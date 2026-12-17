"""Preserve artifact slots, shared shards and health using a plain ORM session."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_artifacts as artifacts
from pwm.game.global_inventory import Stack


@pytest.fixture
def pack():
    """Allow duplicate copies of a single artifact with one Sync step."""
    item = artifacts.Artifact(1, 2, 1, 1, None, 1, None, max_hp_bonus=15, sync_rating=(4, 9))
    return artifacts.ArtifactPack(3, {2301: item}, {}, {601: (2301, 5, 1)}, {601: (2, 603, 2)})


@pytest.fixture
def engine(tmp_path, pack):
    """Start with an occupied position and a second independent character."""
    engine = Accounts(tmp_path / "artifacts.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(4), (5)")
        connection.exec_driver_sql(
            "CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, hp INTEGER, max_hp INTEGER)"
        )
        connection.exec_driver_sql("INSERT INTO global_role_stats VALUES(4, 63, 75)")
        artifacts.initialize_artifacts(db, pack)
        assert pack.acquire(db, 4, 2301, 1)
        assert not pack.acquire(db, 4, 2301, 1)
    return engine


def test_duplicate_types_share_sync_and_shards_but_keep_distinct_positions(engine, pack):
    """Spent shards and Sync affect the owned type only once across all copies."""
    owner = {"id": 4, "level": 1}
    other = {"id": 5, "level": 1}
    stack = Stack(601, 70001, True, 4)
    with Session(engine) as db, db.begin():
        assert pack.acquire(db, 4, 2301, 2)
        assert pack.store_shards(db, other, stack, 1) == 0
        assert pack.store_shards(db, owner, stack, 1) == 4
        assert pack.store_shards(db, owner, stack, 1) == 1
        assert pack.store_shards(db, owner, stack, 1) == 0
        assert pack.rating(db, 4) == 4
        assert pack.salvage_shards(db, owner, stack, 1) is None
        assert pack.upgrade_sync(db, owner, 2301, 2) is not None
        assert pack.upgrade_sync(db, owner, 2301, 2) is None
        assert pack.salvage_shards(db, owner, stack, 1) == (603, 2)
        assert not pack.equip(db, other, 2)
        assert pack.equip(db, owner, 2)
        assert not pack.equip(db, owner, 2)
    with Session(engine) as db:
        assert list(pack.archive(db, 4)) == [(2301, 2, 5)]
        assert pack.rating(db, 4) == 9
        assert pack.rating(db, 5) == 0


def test_ignored_active_bonus_rolls_back_selection_and_maximum_health(engine, pack):
    """Undo the entire selection if the second half of a bonus change fails."""
    with pytest.raises(sqlite3.IntegrityError, match="record artifact health"), Session(engine) as db, db.begin():
        assert pack.equip(db, {"id": 4, "level": 2}, 1)
        db.connection().exec_driver_sql("""
            CREATE TRIGGER reject_active BEFORE UPDATE OF applied_max_hp ON global_active_artifact
            BEGIN SELECT RAISE(IGNORE); END
        """)
        artifacts.reconcile_artifact_health(db, 4, pack.artifacts)
    with Session(engine) as db, db.begin():
        assert db.connection().exec_driver_sql("SELECT hp, max_hp FROM global_role_stats").one() == (63, 75)
        assert pack.equip(db, {"id": 4, "level": 2}, 1)
        assert artifacts.reconcile_artifact_health(db, 4, pack.artifacts)
        artifacts.initialize_artifacts(db, pack)
        assert db.connection().exec_driver_sql("SELECT hp, max_hp FROM global_role_stats").one() == (63, 90)
        artifacts.initialize_artifacts(db, None)
        assert db.connection().exec_driver_sql("SELECT hp, max_hp FROM global_role_stats").one() == (63, 75)
