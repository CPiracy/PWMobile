"""Check YuanBao purchases with delivery to a mailbox on backpack overflow."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_mall import Mall, MallOffer
from pwm.game.global_shop import YUANBAO, initialize_wallet, wallet_balance


def test_overflow_after_failed_debit(tmp_path):
    """Retry a full-bag purchase without keeping the first letter or duplicating the charge."""
    engine = Accounts(tmp_path / "store.db").engine
    bag = BagProfile(1, {1: BagItem(10, True), 2: BagItem(5, False)})
    shop = Mall(100, {7: MallOffer(1, 2, 10, 0, 0, 0, 0, 0)})

    def buy(db):
        """Purchase two bundles while the only inventory slot is occupied."""
        return shop.buy(db, 1, bag, 7, 2, False, 20, now=100, grant=ItemDelivery("bag_or_mail", "Mall", 100))

    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        initialize_wallet(db, {YUANBAO: 100})
        initialize_mail(db)
        assert add_items(db, 1, bag, 2, 1)
        connection.exec_driver_sql("CREATE TRIGGER skip BEFORE INSERT ON global_wallet BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        buy(db)
    with transaction(engine, write=True) as db:
        assert not inbox(db, 1, 100)
        assert wallet_balance(db, 1, YUANBAO, 100) == 100
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        assert buy(db).balance == 80
        assert load_bag(db, 1)[0].item_id == 2
        (letter,) = inbox(db, 1, 100)
        assert (letter.item_id, letter.quantity, letter.bound) == (1, 4, True)
