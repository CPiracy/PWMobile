"""An NPC shop reserves units separately from the remembered buyback history."""

import pytest
from sqlalchemy import select

from pwm.db.accounts import Accounts
from pwm.db.shop import AccountPurchase, RolePurchase, clear_buyback
from pwm.db.transaction import transaction
from pwm.game.global_inventory import BACKPACK, BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_shop import (
    ACCOUNT_DAILY_PURCHASE_SCHEMA,
    BUYBACK_SCHEMA,
    DAILY_PURCHASE_SCHEMA,
    SILVER_COIN,
    WALLET_SCHEMA,
    Offer,
    Shop,
    load_buyback,
)


@pytest.mark.parametrize("period", ["day", "week"])
def test_buyback_preserves_the_stack_but_never_refunds_the_quota(tmp_path, period):
    """Two characters on one account share an offer but repurchase only their own items."""
    path = tmp_path / "npc.db"
    engine = Accounts(path).engine
    bag = BagProfile(4, {310: BagItem(4, True)})
    offers = {
        0: Offer(310, SILVER_COIN, 2, daily_limit=1, daily_limit_scope="account", period=period),
        1: Offer(310, SILVER_COIN, 2, daily_limit=1, period=period),
    }
    shop = Shop(3, 10, 4, 1, {SILVER_COIN: 10}, {3: offers}, {310: (SILVER_COIN, 1)}, True)

    def buy(db, role, index, *, now=100000):
        """Buy one unit using a shared account and a fixed quota day.

        Args:
            db: Transaction for the debit, delivery and quota updates.
            role: Character on the shared account.
            index: Offer with either an account or a character limit.
            now: Simulated world time in Unix seconds.

        Returns:
            The purchase result or None when the selected quota is exhausted.
        """
        return shop.buy(
            db, {"id": role, "level": 1, "profession": 1}, bag, 3, index, 1, account_id="shared", clock=lambda: now
        )

    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1), (2)")
        for ddl in (BAG_SCHEMA, WALLET_SCHEMA, BUYBACK_SCHEMA, DAILY_PURCHASE_SCHEMA, ACCOUNT_DAILY_PURCHASE_SCHEMA):
            connection.exec_driver_sql(ddl)
        stack = buy(db, 1, 0).bag_slots[0]
        assert shop.sell(db, 1, BACKPACK, stack.guid).balance == 9
        assert buy(db, 2, 0) is None
        assert shop.repurchase(db, 2, bag, 3, stack.guid) is None
        assert buy(db, 2, 1).balance == 8
    with transaction(engine, write=True) as db:
        assert load_buyback(db, 1) == {7: stack}
        assert shop.repurchase(db, 1, bag, 3, stack.guid).balance == 8
        assert load_bag(db, 1) == {0: stack}
        assert buy(db, 1, 1).balance == 6
        assert buy(db, 1, 1) is None
        assert len(db.scalars(select(RolePurchase)).all()) == 2
        assert db.scalars(select(AccountPurchase)).one().purchased == 1
        assert shop.sell(db, 1, BACKPACK, stack.guid).balance == 8
        clear_buyback(db, 1)
        assert not load_buyback(db, 1)
    next_period = 100000 + (86400 if period == "day" else 604800)
    with transaction(engine, write=True) as db:
        assert buy(db, 1, 0, now=next_period) is not None
        assert buy(db, 1, 1, now=next_period) is not None
    engine.dispose()
    engine = Accounts(path).engine
    with transaction(engine, write=True) as db:
        for now in (100000, next_period):
            assert buy(db, 1, 0, now=now) is None
            assert buy(db, 1, 1, now=now) is None
        assert len(db.scalars(select(RolePurchase)).all()) == 3
        assert len(db.scalars(select(AccountPurchase)).all()) == 2
