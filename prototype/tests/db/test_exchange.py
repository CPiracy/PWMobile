"""Preserve daily exchanges and their historical Hero counters across delivery methods."""

import sqlite3
from contextlib import closing

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_exchange as exchange
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import GLORY_COIN, initialize_wallet, wallet_balance


def test_exchange_legacy_count_and_mail_rollback(tmp_path):
    """Reuse the legacy allowance after migration and preserve an explicit binding override."""
    path = tmp_path / "store.db"
    engine = Accounts(path).engine
    role = {"id": 1, "level": 30}
    bag = BagProfile(1, {929: BagItem(10, False)})
    shop = exchange.DailyExchange(50, None, {1: exchange.Offer(GLORY_COIN, 929, 10, 3, 3, 30, True)})
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO global_roles VALUES (1)")
        db.execute(BAG_SCHEMA)
        initialize_wallet(db, {GLORY_COIN: 50})
        initialize_mail(db)
        db.execute("CREATE TABLE global_exchange_counts (character_id INTEGER, day INTEGER, purchased INTEGER)")
        db.execute("INSERT INTO global_exchange_counts VALUES (1, 7, 1)")
    with transaction(engine, write=True) as db:
        exchange.create_exchange_schema(db)
        assert shop.purchased(db, 1, 7, 1) == 1
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip BEFORE INSERT ON global_exchange_counts BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        shop.buy(db, role, bag, 1, 2, 7, grant=ItemDelivery("mail", "Exchange", 100))
    with transaction(engine, write=True) as db:
        assert not inbox(db, 1, 100)
        assert wallet_balance(db, 1, GLORY_COIN, 50) == 50
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        trade, purchased = shop.buy(db, role, bag, 1, 2, 7, grant=ItemDelivery("mail", "Exchange", 100))
        assert (trade.balance, purchased) == (30, 3)
        assert shop.buy(db, role, bag, 1, 1, 7) is None
        assert not load_bag(db, 1)
        (letter,) = inbox(db, 1, 100)
        assert (letter.item_id, letter.quantity, letter.bound) == (929, 2, True)
    with closing(sqlite3.connect(path)) as db:
        assert shop.purchased(db, 1, 7, 1) == 3
        assert shop.purchased(db, 1, 8, 1) == 0
