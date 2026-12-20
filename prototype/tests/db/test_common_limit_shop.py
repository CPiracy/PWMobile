"""Exercise common limited shop delivery across cumulative and weekly quotas."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_common_limit_shop as common
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import SILVER_COIN, initialize_wallet, wallet_balance


@pytest.mark.parametrize("weekly", [True, False])
def test_mail_and_quota_after_restart(tmp_path, weekly):
    """Abort both delivery and debit if saving the cumulative or weekly count fails."""
    path = tmp_path / "store.db"
    engine = Accounts(path).engine
    role = {"id": 1, "level": 1}
    bag = BagProfile(1, {73190: BagItem(10, True)})
    offer = common.LimitOffer(1, 2, 73190, 7, 2, -1, 1)
    shop = common.CommonLimitShop(50, {71: offer}, weekly_quota=weekly)
    name = "global_common_limit_weekly_purchases" if weekly else "global_common_limit_purchases"
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(common.WEEKLY_PURCHASE_SCHEMA if weekly else common.PURCHASE_SCHEMA)
        initialize_wallet(db, {SILVER_COIN: 50})
        initialize_mail(db)
        connection.exec_driver_sql(f"CREATE TRIGGER skip BEFORE INSERT ON {name} BEGIN SELECT RAISE(IGNORE); END")

    def purchase(db, now):
        """Redeem two units from the only visible page."""
        return shop.buy(db, role, bag, 71, 2, 14, now=now, grant=ItemDelivery("mail", "Shop", now))

    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        purchase(db, 100)
    with transaction(engine, write=True) as db:
        assert not inbox(db, 1, 100)
        assert wallet_balance(db, 1, SILVER_COIN, 50) == 50
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        assert purchase(db, 100)[0].balance == 36
    engine.dispose()
    engine = Accounts(path).engine
    with transaction(engine, write=True) as db:
        assert purchase(db, 100) is None
        assert (purchase(db, 604900) is not None) == weekly
        assert len(inbox(db, 1, 604900)) == 1 + weekly
        assert not load_bag(db, 1)
    engine.dispose()
    engine = Accounts(path).engine
    with transaction(engine, write=True) as db:
        assert purchase(db, 100) is None
        assert purchase(db, 604900) is None
        assert len(inbox(db, 1, 604900)) == 1 + weekly
        assert wallet_balance(db, 1, SILVER_COIN, 50) == 36 - 14 * weekly
