"""Keep the limited shop quota, delivery and debit in the same transaction."""

import sqlite3

import pytest

from pwm.config.models import Settings
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_limit_shop as limited
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import BOUND_INGOTS, initialize_wallet, wallet_balance
from pwm.game.global_world_time import calendar
from pwm.protocol.global_wire import integer


def test_replay_mail_after_failed_quota_and_day_change(tmp_path):
    """Retry a skipped quota write and reset at the configured game day boundary."""
    engine = Accounts(tmp_path / "shop.db").engine
    settings = Settings.model_validate({"game": {"day_start": "05:00"}})
    role = {"id": 1, "level": 1}
    bag = BagProfile(1, {4950: BagItem(10, True)})
    shop = limited.LimitShop(6, 300, {37: limited.DailyLimitOffer(4950, 1, 170, 98, 1, 200000, 41, 0)})
    order = integer(1, 6) + integer(2, 37) + integer(3, 1) + integer(4, 0)
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(limited.PURCHASE_SCHEMA)
        initialize_wallet(db, {BOUND_INGOTS: 300})
        initialize_mail(db)
        connection.exec_driver_sql(
            "CREATE TRIGGER skip BEFORE INSERT ON global_limit_shop_purchases BEGIN SELECT RAISE(IGNORE); END"
        )

    def purchase(db, now):
        """Execute a single order through the same grant callback as the TCP handler."""
        return shop.buy(db, role, bag, order, now=now, grant=ItemDelivery("mail", "Shop", now))

    with calendar(settings.game):
        with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
            purchase(db, 17999)
        with transaction(engine, write=True) as db:
            assert not inbox(db, 1, 17999)
            assert wallet_balance(db, 1, BOUND_INGOTS, 300) == 300
            db.connection().exec_driver_sql("DROP TRIGGER skip")
            assert purchase(db, 17999)[0].balance == 202
            assert purchase(db, 17999) is None
            assert purchase(db, 18000)[0].balance == 104
            assert len(inbox(db, 1, 18000)) == 2
            assert not load_bag(db, 1)
