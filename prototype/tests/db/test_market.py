"""Exercise the full lifetime of a listing in SQLAlchemy world sessions."""

from pwm.db.accounts import Accounts
from pwm.db.market import DealRecord, LotRecord, MarketRecord, open_owner
from pwm.db.transaction import transaction
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_market import (
    GOLD_INGOTS,
    MarketItem,
    MarketProfile,
    approve,
    close_market,
    due_deals,
    initialize_market,
    load_deals,
    open_market,
    purchase_from_engine,
    reserve,
)
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA


def test_reopen_before_seller_payout(tmp_path):
    """Only the live stand is visible, but a closed stand can still pay the original seller."""
    engine = Accounts(tmp_path / "market.db").engine
    profile = MarketProfile(
        {2301: MarketItem(10, GOLD_INGOTS, 100, 800, -1)},
        2,
        0,
        10,
        {SILVER_COIN: 0, GOLD_INGOTS: 600},
        approval_delay_seconds=20,
    )
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1), (2)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(WALLET_SCHEMA)
        initialize_market(db)
        initialize_mail(db)
        first = open_market(db, 1, "Supply", quota=60)
        stack = add_items(db, 1, BagProfile(4, {2301: BagItem(99, False)}), 2301, 2)[0]
        lot = reserve(db, profile, 1, stack.guid, 100, 2, 999).lot
        assert open_owner(db, first.id) == 1
    _, sale = purchase_from_engine(engine, profile, 2, first.id, lot.guid, 2, 1000)
    with transaction(engine, write=True) as db:
        assert close_market(db, 1, 1001) == []
        second = open_market(db, 1, "Refill", quota=600)
        assert second.id != first.id
        assert open_owner(db, first.id) is None
        assert open_owner(db, second.id) == 1
        assert (second.quota, second.quota_max) == (40, 60)
        assert due_deals(db, 1019) == []
        assert due_deals(db, 1020) == [sale.deal.id]
        assert load_deals(db, first.id) == [sale.deal]
        assert load_deals(db, second.id) == []
        assert approve(db, sale.deal.id, 1020).bound_ingots == 180
        assert approve(db, sale.deal.id, 1020) is None
    with transaction(engine) as db:
        assert db.get(MarketRecord, first.id).closed == 1
        assert db.get(LotRecord, lot.id).listed_at == 999
        assert db.get(DealRecord, sale.deal.id).approved_at == 1020
        assert len(inbox(db, 1, 1020)) == 1
