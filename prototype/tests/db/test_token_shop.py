"""Keep coins, versioned quotas and token shop purchases in a single transaction."""

import sqlite3
from dataclasses import replace

import pytest

from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_token_shop as tokens
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import YUANBAO, initialize_wallet


def test_token_purchase_preserves_version_and_binding(tmp_path):
    """Retry a failed offer count without double spending or carrying coins into the next event."""
    engine = Accounts(tmp_path / "store.db").engine
    role = {"id": 1, "level": 1}
    bag = BagProfile(1, {7: BagItem(10, True)})
    offer = tokens.TokenOffer(goods_id=5, save_index=0, item_id=7, stack=3, count_limit=2, min_level=1, price=4)
    shop = tokens.TokenShop(
        version=42,
        start=1,
        end=2,
        min_level=1,
        starting_yuanbao=100,
        coin_price=2,
        coin_limit=10,
        token_limit=10,
        max_save_index=2,
        offer=offer,
    )

    def buy(db):
        """Exchange event coins for one complete order."""
        return shop.buy_offer(db, role, bag, 5, 2, 8, grant=ItemDelivery("mail", "Tokens", 1))

    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        connection.exec_driver_sql(BAG_SCHEMA)
        connection.exec_driver_sql(tokens.TOKEN_COUNT_SCHEMA)
        connection.exec_driver_sql(tokens.TOKEN_WALLET_SCHEMA)
        initialize_wallet(db, {YUANBAO: 100})
        initialize_mail(db)
        assert shop.buy_coins(db, 1, 10) == 80
        connection.exec_driver_sql(
            "CREATE TRIGGER skip BEFORE INSERT ON global_token_shop_counts BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        buy(db)
    with transaction(engine, write=True) as db:
        assert not inbox(db, 1, 1)
        assert shop.wallet(db, 1) == (10, 10)
        db.connection().exec_driver_sql("DROP TRIGGER skip")
        assert buy(db) == {}
        assert not load_bag(db, 1)
    with transaction(engine) as db:
        assert shop.wallet(db, 1) == (2, 10)
        assert replace(shop, version=43).wallet(db, 1) == (0, 0)
        (letter,) = inbox(db, 1, 1)
        assert (letter.item_id, letter.quantity, letter.bound) == (7, 6, True)
