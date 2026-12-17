"""An unavailable gift must preserve the caller's other work and allow a status reply."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_new_server_gift import SCHEMA, NewServerGift
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, save_wallet_balance, wallet_balance


@pytest.mark.parametrize("session", [False, True])
def test_gift_rollback_preserves_outer_transaction(tmp_path, session):
    """Reject a two-item gift when only one bag slot is available.

    The failed grant must leave the bag empty and the gift available
    without undoing the earlier wallet update.

    Args:
        tmp_path: Directory for the shared rewards database.
        session: Use the world session instead of a standalone SQLite connection.
    """
    path = tmp_path / "rewards.db"
    engine = Accounts(path).engine
    bag = BagProfile(1, {12: BagItem(1, True), 13: BagItem(1, True)})
    gift = NewServerGift.parse(
        {"rewards": [{"items": [{"item_id": 12, "quantity": 1}, {"item_id": 13, "quantity": 1}]}]}, bag
    )
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        for ddl in (BAG_SCHEMA, WALLET_SCHEMA, SCHEMA):
            connection.exec_driver_sql(ddl)
    with transaction(engine, write=True) if session else closing(sqlite3.connect(path)) as db:
        save_wallet_balance(db, 1, SILVER_COIN, 9)
        assert gift.claim(db, 1, 1, bag, 0) is None
        assert gift.progress(db, 1, 1) == (0, True)
        assert load_bag(db, 1) == {}
        assert wallet_balance(db, 1, SILVER_COIN, 0) == 9
