"""Keep the limited shop quota, delivery and debit in the same transaction."""

import sqlite3
from dataclasses import replace

import pytest
from protocol.fixture_fields import integer, scalar_fields

from pwm.config.models import Settings
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_limit_shop as limited
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import BOUND_INGOTS, initialize_wallet, wallet_balance
from pwm.game.global_world_time import calendar


@pytest.mark.parametrize("rollback_clock", [False, True])
def test_replay_mail_after_failed_quota_and_day_change(tmp_path, rollback_clock):
    """Keep the day's purchase quota across catalogue changes, restarts and clock correction."""
    path = tmp_path / "shop.db"
    engine = Accounts(path).engine
    settings = Settings.model_validate({"game": {"day_start": "05:00"}})
    role = {"id": 1, "level": 1}
    bag = BagProfile(1, {4950: BagItem(10, True)})
    shop = limited.LimitShop(6, 300, {37: limited.DailyLimitOffer(4950, 1, 170, 98, 1, 200000, 41, 0)})

    def order(version):
        """Build one purchase request for the named catalogue version."""
        return integer(1, version) + integer(2, 37) + integer(3, 1) + integer(4, 0)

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

    def purchase(db, now, version=None):
        """Execute one local purchase against the active or explicitly quoted catalogue."""
        return shop.buy(
            db,
            role,
            bag,
            order(shop.version if version is None else version),
            now=now,
            grant=ItemDelivery("mail", "Shop", now),
        )

    def remaining(db, now):
        """Read the current version and remaining quota from the published catalogue."""
        row = dict(scalar_fields(shop.snapshot(db, role["id"], now)))
        return row[1], row[7]

    with calendar(settings.game):
        with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
            purchase(db, 17999)
        with transaction(engine, write=True) as db:
            assert not inbox(db, 1, 17999)
            assert wallet_balance(db, 1, BOUND_INGOTS, 300) == 300
            db.connection().exec_driver_sql("DROP TRIGGER skip")
            assert purchase(db, 17999)[0].balance == 202
            assert purchase(db, 17999) is None
        engine.dispose()
        engine = Accounts(path).engine
        shop = replace(shop, version=7)
        with transaction(engine, write=True) as db:
            assert remaining(db, 17999) == (7, 0)
            assert purchase(db, 17999, version=6) is None
            assert purchase(db, 17999) is None
            assert len(inbox(db, 1, 17999)) == 1
            assert wallet_balance(db, 1, BOUND_INGOTS, 300) == 202
            assert purchase(db, 18000)[0].balance == 104
        engine.dispose()
        engine = Accounts(path).engine
        shop = replace(shop, version=6)
        with transaction(engine, write=True) as db:
            assert remaining(db, 18000) == (6, 0)
            assert purchase(db, 18000, version=7) is None
            assert purchase(db, 18000) is None
            if rollback_clock:
                quota = remaining(db, 17999)
                refused = purchase(db, 17999) is None
                assert (quota, refused) == ((6, 0), True)
                shop = replace(shop, offers={37: replace(shop.offers[37], limit=2)})
                assert remaining(db, 17999) == (6, 0)
                assert purchase(db, 17999) is None
                assert remaining(db, 18000) == (6, 1)
                shop = replace(shop, offers={37: replace(shop.offers[37], limit=1)})
                assert remaining(db, 18000) == (6, 0)
                assert purchase(db, 18000) is None
            assert len(inbox(db, 1, 18000)) == 2
            assert wallet_balance(db, 1, BOUND_INGOTS, 300) == 104
            assert not load_bag(db, 1)
        with transaction(engine, write=True) as db:
            next_day = 18000 + 86400
            assert remaining(db, next_day) == (6, 1)
            assert purchase(db, next_day)[0].balance == 6
            assert purchase(db, next_day) is None
            assert len(inbox(db, 1, next_day)) == 3
