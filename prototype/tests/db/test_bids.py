"""World auction settlement in independent SQLAlchemy sessions."""

import sqlite3

import pytest

from pwm.db.accounts import Accounts
from pwm.db.auction import BidDelivery, BidLot
from pwm.db.transaction import transaction
from pwm.game import local_auction_bid as bids
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_shop import WALLET_SCHEMA, wallet_balance


def test_overbid_and_settle_notify_only_after_commit(tmp_path):
    """Retry a skipped delivery without releasing the reserve or publishing a duplicate."""
    engine = Accounts(tmp_path / "auction.db").engine
    bag = BagProfile(4, {10: BagItem(99, False)})
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, account_id TEXT)")
        connection.exec_driver_sql("INSERT INTO characters VALUES(1,'Seller','a'), (2,'First','b'), (3,'Winner','c')")
        connection.exec_driver_sql("CREATE TABLE global_roles(character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(1), (2), (3)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(WALLET_SCHEMA)
        bids.initialize(db)
        stack = add_items(db, 1, bag, 10, 1)[0]
    lot = bids.create_bid_lot(engine, 1, 200, lambda: 90, bag=bag, item_guid=stack.guid)
    assert bids.place_bid(engine, lot, 2, 20, lambda: 100, initial=60, bag=bag) == 40
    assert bids.place_bid(engine, lot, 3, 40, lambda: 101, initial=60, bag=bag) == 20
    published = []

    def publish(account_id, role_id, changes):
        """Read the committed price and winning stack from another transaction.

        Args:
            account_id: Account to notify after settlement.
            role_id: Winner whose bag must contain the delivery.
            changes: Bag slots announced to the winner.
        """
        with transaction(engine) as db:
            assert db.get(BidDelivery, lot).price == 40
            assert load_bag(db, role_id) == changes
        published.append((account_id, role_id))

    def settle():
        """Retry settlement of the same expired lot at a fixed time.

        Returns:
            Whether this attempt closed the lot.

        Raises:
            sqlite3.IntegrityError: The trigger rejected the delivery update.
        """
        return bids.close_bid_lot(engine, lot, lambda: 200, initial=60, bag=bag, viewer_id=2, publish_delivery=publish)

    with transaction(engine, write=True) as db:
        db.connection().exec_driver_sql(
            "CREATE TRIGGER refuse BEFORE UPDATE ON lab_auction_bid_deliveries BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        settle()
    assert published == []
    with transaction(engine, write=True) as db:
        assert db.get(BidLot, lot).closed_at is None
        assert wallet_balance(db, 2, bids.BID_CREDIT_CURRENCY, 60) == 60
        assert wallet_balance(db, 1, bids.BID_CREDIT_CURRENCY, 60) == 60
        assert load_bag(db, 3) == {}
        db.connection().exec_driver_sql("DROP TRIGGER refuse")
    assert settle()
    assert not settle()
    assert published == [("c", 3)]
    with transaction(engine) as db:
        assert wallet_balance(db, 1, bids.BID_CREDIT_CURRENCY, 60) == 100
        assert bids.sale_history(db, 1)[0]["side"] == "seller"
        assert bids.sale_history(db, 3)[0]["side"] == "buyer"
