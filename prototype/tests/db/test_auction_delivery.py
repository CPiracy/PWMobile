"""Exercise bag delivery, fallback and migration of original fixed-price receipts."""

import sqlite3

import pytest

from pwm.db import listings
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_auction as auction
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import WALLET_SCHEMA, YUANBAO, wallet_balance
from pwm.game.local_rules import RuleError

PROFILE = auction.AuctionProfile(frozenset({21}), 200, 3, 1, 100, 1, 200, 1, 10, 1, 90)


@pytest.fixture
def listing(tmp_path):
    """Offer one unbound stack with an original GUID and a fixed-price quote."""
    engine = Accounts(tmp_path / "listings.db").engine
    bag = BagProfile(1, {21: BagItem(99, False), 22: BagItem(1, False)})
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, account_id TEXT)")
        connection.exec_driver_sql("INSERT INTO characters VALUES (1,'Uma','one'),(2,'Lee','two')")
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(1),(2)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(WALLET_SCHEMA)
        auction.initialize_auction(db)
        initialize_mail(db)
        stack = add_items(db, 1, bag, 21, 2)[0]
        assert auction.list_stack(db, PROFILE, 1, stack.guid, 5, 50, 100)
        lot = auction.owned_lots(db, 1)[0]
    return engine, bag, stack, auction.LOT_GUID_BASE + lot["id"]


def test_public_page_and_purchase_share_the_full_listing_window(listing):
    """Hide a future listing after a clock rollback without altering its saved state.

    Args:
        listing: Two-account database already containing the first escrowed stack.
    """
    engine, bag, _, first_guid = listing
    first_id = first_guid - auction.LOT_GUID_BASE
    with transaction(engine, write=True) as db:
        second_stack = add_items(db, 1, bag, 21, 1)[0]
        assert auction.list_stack(db, PROFILE, 1, second_stack.guid, 5, 50, 110)
        _, second = auction.owned_lots(db, 1)
        second_id = second["id"]
    second_guid = auction.LOT_GUID_BASE + second_id
    with transaction(engine) as db:
        for now, expected in (
            (99, []),
            (100, [first_id]),
            (105, [first_id]),
            (110, [first_id, second_id]),
            (190, [second_id]),
            (200, []),
        ):
            for offset in range(3):
                total, rows = listings.page(db, now, 21, 1, offset)
                assert total == len(expected)
                assert [row["id"] for row in rows] == expected[offset : offset + 1]
            assert [key for key in (first_id, second_id) if listings.offered_lot(db, key, now)] == expected

    with pytest.raises(RuleError, match="auction_lot_unavailable"), transaction(engine, write=True) as db:
        auction.buy_out(db, "two", 2, second_guid, 50, 105, 100, bag=bag, delivery="bag")
    with transaction(engine, write=True) as db:
        assert not load_bag(db, 2)
        assert not inbox(db, 2, 105)
        assert wallet_balance(db, 1, YUANBAO, 100) == wallet_balance(db, 2, YUANBAO, 100) == 100
        assert listings.receipt(db, second_id) is None
        receipt, changed, payout = auction.buy_out(db, "two", 2, second_guid, 50, 110, 100, bag=bag, delivery="bag")
        assert receipt["lot_id"] == second_guid and changed == {0: second_stack}
        assert payout == ("one", 1, 150)
        assert wallet_balance(db, 2, YUANBAO, 100) == 50
        total, rows = listings.page(db, 110, 0, 10, 0)
        assert total == 1 and [row["id"] for row in rows] == [first_id]


def test_keep_stack_and_retry_even_after_policy_change(listing):
    """Restore a whole stack after rollback, with no transfer or charge on replay."""
    engine, bag, stack, guid = listing
    with transaction(engine, write=True) as db:
        db.connection().exec_driver_sql(
            "CREATE TRIGGER skip BEFORE INSERT ON lab_auction_sales BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        auction.buy_out(db, "two", 2, guid, 50, 101, 100, bag=bag, delivery="bag")
    with transaction(engine, write=True) as db:
        assert not load_bag(db, 2)
        assert wallet_balance(db, 2, YUANBAO, 100) == 100
        assert wallet_balance(db, 1, YUANBAO, 100) == 100
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        receipt, changed, payout = auction.buy_out(db, "two", 2, guid, 50, 101, 100, bag=bag, delivery="bag")
        assert receipt["mail_guid"] is None and changed == {0: stack}
        assert payout == ("one", 1, 150)
    with transaction(engine, write=True) as db:
        assert auction.buy_out(db, "two", 2, guid, 50, 102, 100) == (receipt, None, None)
        assert load_bag(db, 2) == {0: stack}
        assert not inbox(db, 2, 102)
        assert wallet_balance(db, 2, YUANBAO, 100) == 50


def test_full_bag_preserves_lot_or_sends_original_mail(listing):
    """Allow explicit overflow only and keep the original mail receipt after upgrading."""
    engine, bag, _, guid = listing
    with transaction(engine, write=True) as db:
        assert add_items(db, 2, bag, 22, 1)
    with pytest.raises(RuleError, match="auction_bag_full"), transaction(engine, write=True) as db:
        auction.buy_out(db, "two", 2, guid, 50, 101, 100, bag=bag, delivery="bag")
    with transaction(engine, write=True) as db:
        assert len(auction.owned_lots(db, 1)) == 1
        assert wallet_balance(db, 2, YUANBAO, 100) == 100
        receipt, mail, _ = auction.buy_out(db, "two", 2, guid, 50, 102, 100, bag=bag, delivery="bag_or_mail")
        assert receipt["mail_guid"] == mail.guid
        db.connection().exec_driver_sql("ALTER TABLE lab_auction_sales DROP COLUMN delivered_to_bag")
    with transaction(engine, write=True) as db:
        auction.initialize_auction(db)
        assert auction.buy_out(db, "two", 2, guid, 50, 103, 100, bag=bag, delivery="bag") == (receipt, None, None)
        assert inbox(db, 2, 103) == [mail]
