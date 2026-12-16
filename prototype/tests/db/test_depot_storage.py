"""Exercise bag transfers against a plain ORM session and an existing SQLite guild."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_depot as depot
from pwm.game import local_guild
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag


@pytest.fixture
def stores(tmp_path):
    """Prepare a guild and two separate sources of inventory for one role."""
    engine = Accounts(tmp_path / "depot.db").engine
    items = BagProfile(3, {14: BagItem(99, False)})
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE characters(id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO characters VALUES(7)")
        connection.exec_driver_sql("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(7)")
        local_guild.initialize(connection.connection.driver_connection)
        connection.exec_driver_sql("INSERT INTO local_guilds (id, name, leader_id) VALUES (9, 'Party', 7)")
        for schema in BAG_SCHEMA, depot.DEPOT_SCHEMA, depot.DEPOT_FLAGS_SCHEMA, depot.ACCOUNT_STORAGE_SCHEMA:
            connection.exec_driver_sql(schema)
    with Session(engine) as db, db.begin():
        stack = add_items(db, 7, items, 14, 3)[0]
    return engine, items, stack


@pytest.mark.parametrize("guild", [9, None])
def test_shared_storage_preserves_original_stack_and_owner(stores, guild):
    """Require the verified owner for withdrawal and keep the original identity."""
    engine, items, stack = stores
    with Session(engine) as db, db.begin():
        assert depot.move_shared_storage(db, "one", 7, items, 2, stack.guid, deposit=True, guild_id=guild) == (
            0,
            0,
            stack,
        )
        assert not load_bag(db, 7)
        assert depot.load_shared_storage(db, "one", guild_id=guild) == {0: stack}
    with Session(engine) as db, db.begin():
        wrong = 10 if guild else None
        assert depot.move_shared_storage(db, "two", 7, items, 2, stack.guid, deposit=False, guild_id=wrong) is None
        assert depot.move_shared_storage(db, "one", 7, items, 2, stack.guid, deposit=False, guild_id=guild) == (
            0,
            0,
            stack,
        )
        assert load_bag(db, 7) == {0: stack}


def test_depot_transfer_cannot_duplicate_stack(stores):
    """Reject an existing copy in a different store and roll back a skipped deletion."""
    engine, items, stack = stores
    profile = depot.DepotProfile(2, frozenset({14}), {})
    with Session(engine) as db, db.begin():
        db.connection().exec_driver_sql(
            "INSERT INTO global_account_storage VALUES (?, 'elsewhere', 0, 14, 0, 3)", (stack.guid,)
        )
        assert depot.move_depot(db, 7, items, profile, stack.guid, deposit=True) is None
        db.connection().exec_driver_sql("DELETE FROM global_account_storage")
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip_transfer BEFORE DELETE ON global_bag BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), Session(engine) as db, db.begin():
        depot.move_depot(db, 7, items, profile, stack.guid, deposit=True)
    with Session(engine) as db, db.begin():
        assert load_bag(db, 7) == {0: stack}
        assert not depot.load_depot(db, 7)
