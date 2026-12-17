"""Settlement of a displayed fixed-price lot in a SQLAlchemy world."""

from pwm.db.accounts import Accounts
from pwm.db.listings import Listing, Sale
from pwm.db.transaction import transaction
from pwm.game import global_auction as auction
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import WALLET_SCHEMA, YUANBAO, wallet_balance


def test_replay_after_listing_disappears(tmp_path):
    """The original buyer can recover the receipt without paying again or getting more mail."""
    engine = Accounts(tmp_path / "listings.db").engine
    profile = auction.AuctionProfile(frozenset({21}), 200, 3, 1, 100, 1, 200, 1, 10, 1, 90)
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
        bag = BagProfile(2, {21: BagItem(99, False)})
        stack = add_items(db, 1, bag, 21, 2)[0]
        assert auction.list_stack(db, profile, 1, stack.guid, 5, 50, 100)
        lot = auction.owned_lots(db, 1)[0]
        guid = auction.LOT_GUID_BASE + lot["id"]
    with transaction(engine, write=True) as db:
        receipt, mail, payout = auction.buy_out(db, "two", 2, guid, 50, 101, 100, item_id=21)
        assert payout == ("one", 1, 150)
        assert mail.quantity == 2
        assert auction.owned_lots(db, 1) == []
        assert auction.cancel_listing(db, 1, guid, 102) is None
    with transaction(engine, write=True) as db:
        assert auction.buy_out(db, "two", 2, guid, 50, 300, 100, item_id=21) == (receipt, None, None)
        assert db.get(Listing, lot["id"]).source_guid == stack.guid
        assert db.get(Sale, lot["id"]).purchased_at == 101
        assert wallet_balance(db, 2, YUANBAO, 100) == 50
        assert len(inbox(db, 2, 300)) == 1
        assert auction.sale_history(db, 1)[0]["side"] == "seller"
