"""Run inventory operations on the same connection as the wallet."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.inventory import BagStack, KitbagStack, reserve_bag_guids, stored_elsewhere
from pwm.db.transaction import transaction
from pwm.db.wallet import Wallet, save_wallet_balance
from pwm.game.global_inventory import BAG_SCHEMA, KITBAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_shop import initialize_wallet


def test_inventory_rollback_and_guid_order(tmp_path):
    """Debit, grant and fail the second grant without losing the first stack or GUID."""
    engine = Accounts(tmp_path / "store.db").engine
    bag = BagProfile(4, {310: BagItem(4, True)})
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1), (2)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(KITBAG_SCHEMA)
        initialize_wallet(db, {})
        save_wallet_balance(db, 1, 10, 52)
        add_items(db, 1, bag, 310, 3)
        connection.exec_driver_sql(
            "CREATE TRIGGER refuse BEFORE INSERT ON global_kitbag BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        save_wallet_balance(db, 1, 10, 0)
        add_items(db, 1, bag, 310, 2)
        add_items(db, 1, bag, 310, 1, kitbag=True)
    with transaction(engine, write=True) as db:
        assert db.get(Wallet, (1, 10)).balance == 52
        assert db.get(BagStack, 1).quantity == 3
        assert db.get(BagStack, 2) is None
        assert load_bag(db, 1, kitbag=True) == {}
        db.connection().exec_driver_sql("DROP TRIGGER refuse")
        add_items(db, 2, bag, 310, 1, kitbag=True)
        add_items(db, 1, bag, 310, 2)
        assert db.get(KitbagStack, 2).character_id == 2
        assert db.get(BagStack, 3).quantity == 1
        assert load_bag(db, 2) == {}


def test_reserved_guid_survives_empty_bag_and_legacy_knapsack(tmp_path):
    """Continue above every saved identity using an ordinary ORM session."""
    engine = Accounts(tmp_path / "legacy.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        assert list(reserve_bag_guids(db, 2)) == [1, 2]
        assert not stored_elsewhere(db, 2)
        connection.exec_driver_sql(KITBAG_SCHEMA)
        connection.exec_driver_sql("INSERT INTO global_kitbag VALUES(31, 1, 0, 7, 0, 1)")
        assert stored_elsewhere(db, 31)
        assert not stored_elsewhere(db, 31, excluding="global_kitbag")
        assert not stored_elsewhere(db, 31, excluding=KitbagStack)
        assert stored_elsewhere(db, 31, excluding=BagStack)
        assert list(reserve_bag_guids(db, 1)) == [32]
    with Session(engine) as db, db.begin():
        assert list(reserve_bag_guids(db, 2)) == [33, 34]
