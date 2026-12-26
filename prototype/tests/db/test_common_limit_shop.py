"""Exercise common limited shop delivery across cumulative and weekly quotas."""

import sqlite3
from dataclasses import replace

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_common_limit_shop as common
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import SILVER_COIN, initialize_wallet, wallet_balance
from pwm.protocol.catalog import command_type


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


def test_workshop_supply_remains_visible_and_purchasable_across_rotation(tmp_path):
    """Offer workshop stock alongside the active rotating page."""
    engine = Accounts(tmp_path / "workshop.db").engine
    role = {"id": 1, "level": 1}
    bag = BagProfile(3, {item: BagItem(10, False) for item in (7000, 7100, 705)})
    first = common.LimitOffer(1, 0, 7000, 7, 2, -1, 1)
    shop = common.CommonLimitShop(
        50,
        {1: first, 2: replace(first, item_id=705, include_in_rotation=False), 3: replace(first, item_id=7100)},
        rotation=common.ShopRotation(starts_at=100, page_size=1, period_seconds=10),
    )
    packet = command_type(common.SYNC_COMMON_LIMIT_SHOP)
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(common.PURCHASE_SCHEMA)
        initialize_wallet(db, {SILVER_COIN: 50})
        for now, expected, hidden in ((99, {705}, 1), (100, {705, 7000}, 3), (110, {705, 7100}, 1)):
            catalog = packet.FromString(shop.snapshot(db, role, 1, now))
            assert set(catalog.f2) == expected
            assert shop.buy(db, role, bag, hidden, 1, 7, now=now) is None
        assert shop.buy(db, role, bag, 2, 1, 7, now=110)
        assert shop.buy(db, role, bag, 2, 1, 7, now=99)
        assert shop.buy(db, role, bag, 2, 1, 7, now=120) is None
