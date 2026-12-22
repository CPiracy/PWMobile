"""Retain ranks in active escrow, excluding completed auction receipts."""

import sqlite3
from contextlib import closing
from functools import partial

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.db import fate, listings
from pwm.db.errors import IntegrityError
from pwm.db.migrations import fate_triggers
from pwm.db.query import run_ddl
from pwm.game import global_auction as auction
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, consume_item_stack, load_bag
from pwm.game.global_mail import claim
from pwm.game.global_shop import YUANBAO, wallet_balance


def test_rank_follows_direct_auction_delivery_until_consumed(tmp_path, monkeypatch):
    """Retain the original rank until escrow closes without a remaining identity.

    Args:
        tmp_path: Directory for an isolated persistent world.
        monkeypatch: Fixture for simulating the previous trigger installation.
    """
    charm, material = 971101, 971102
    bag = BagProfile(5, {charm: BagItem(1, False), material: BagItem(4, True)})
    launch = partial(
        GlobalGameServer,
        port=0,
        scene=Scene(1, (0, 0, 0)),
        send_mask=b"x",
        bag=bag,
        mail=[],
        fate_presets=True,
        fate_min_level=1,
        fate_charms={
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "resonance_strength": 1,
            "upgrade": {"item_id": material, "quantity": 1, "strength": 7},
        },
        auction={
            "items": [charm],
            "starting_silver": 200,
            "max_lots": 4,
            "base_min": 1,
            "base_max": 100,
            "buyout_min": 1,
            "buyout_max": 200,
            "fee_rate": 1,
            "max_fee": 10,
            "step_percent": 1,
            "presentation_seconds": 90,
            "buyout_starting_balance": 100,
        },
    )
    open_world = partial(
        LocalWorldServer, tmp_path / "world.db", port=0, accounts={"seller": "x" * 32, "buyer": "y" * 32}
    )
    with open_world() as world, monkeypatch.context() as legacy:
        legacy.setattr(
            fate_triggers,
            "ITEM_CONTAINERS",
            tuple(table for table in fate_triggers.ITEM_CONTAINERS if table != "global_auction_lots"),
        )
        with launch(world) as game:
            seller = world.account_for_session("seller")
            role = game.create_role("seller", "Ranked Vendor", {2: 0, 3: 1}, [])["id"]
            customer = game.create_role("buyer", "Ranked Buyer", {2: 0, 3: 1}, [])["id"]
            assert game.grant_item("seller", role, charm, 4)
            assert game.grant_item("seller", role, material, 4)
            with world.transaction() as database:
                guids = [stack.guid for stack in load_bag(database, role).values() if stack.item_id == charm]
            for guid in guids:
                game.fate_charm_state(seller, role, {"action": "equip", "slot": 1, "preset": 0, "guid": guid})
                state = game.fate_charm_state(seller, role, {"action": "upgrade", "guid": guid})
                assert guid in state["upgraded"]

    with open_world() as world, launch(world) as game:
        seller = world.account_for_session("seller")
        with world.transaction(write=True) as database:
            for guid in guids:
                assert auction.list_stack(database, game.auction, role, guid, 5, 50, 100)
                assert fate.has_upgrade(database, guid)
            lots = auction.owned_lots(database, role)
            offered, cancelled, expired, mailed = [auction.LOT_GUID_BASE + lot["id"] for lot in lots]
            assert not load_bag(database, role)
        assert game.fate_charm_state(seller, role)["slots"] == {}

    with open_world() as world, launch(world) as game:
        buyer = world.account_for_session("buyer")
        buyout = partial(
            auction.buy_out,
            account_id="buyer",
            role_id=customer,
            lot_guid=offered,
            price=50,
            now=101,
            initial=100,
            bag=bag,
            delivery="bag",
        )
        with world.transaction(write=True) as database:
            assert all(fate.has_upgrade(database, guid) for guid in guids)
            run_ddl(
                database,
                "CREATE TRIGGER reject_receipt BEFORE INSERT ON lab_auction_sales BEGIN SELECT RAISE(IGNORE); END",
            )
        with pytest.raises(IntegrityError), world.transaction(write=True) as database:
            buyout(database)
        with world.transaction(write=True) as database:
            assert not load_bag(database, customer)
            assert all(fate.has_upgrade(database, guid) for guid in guids)
            assert wallet_balance(database, customer, YUANBAO, 100) == 100
            run_ddl(database, "DROP TRIGGER reject_receipt")
            receipt, changed, _ = buyout(database)
            assert changed[0].guid == guids[0]
            assert receipt["mail_guid"] is None
            assert fate.has_upgrade(database, guids[0])
        assert game.fate_charm_state(buyer, customer)["slots"] == {}
        state = game.fate_charm_state(buyer, customer, {"action": "equip", "slot": 1, "preset": 0, "guid": guids[0]})
        assert (state["upgraded"], state["strength_bonus"]) == ([guids[0]], 10)

        with world.transaction(write=True) as database:
            consume_item_stack(database, customer, 0, changed[0], 1)
            assert not fate.has_upgrade(database, guids[0])
            assert buyout(database) == (receipt, None, None)
            assert not fate.has_upgrade(database, guids[0])
            returned = auction.cancel_listing(database, role, cancelled, 110)
            assert returned is not None
            assert not fate.has_upgrade(database, guids[1])
            mail_receipt, letter, _ = auction.buy_out(
                database, "buyer", customer, mailed, 50, 111, 100, bag=bag, delivery="mail"
            )
            assert mail_receipt["mail_guid"] == letter.guid
            assert not fate.has_upgrade(database, guids[3])
            assert claim(database, customer, letter.guid, 111, bag, {})
            assert load_bag(database, customer)[0].guid not in guids
            assert not listings.offered_lot(database, expired - auction.LOT_GUID_BASE, 190)
            assert fate.has_upgrade(database, guids[2])
            (expiry_letter,) = auction.expire_local_listings(database, role, 190)
            assert not fate.has_upgrade(database, guids[2])
            for letter in (returned, expiry_letter):
                assert claim(database, role, letter.guid, 190, bag, {})
            assert len(load_bag(database, role)) == 2
            assert not set(guids) & {stack.guid for stack in load_bag(database, role).values()}
            assert not any(fate.has_upgrade(database, guid) for guid in guids)


@pytest.mark.parametrize("remaining", [None, "global_auction_lots", "lab_auction_sales"])
@pytest.mark.parametrize("refresh", [False, True])
def test_rank_cleanup_with_incomplete_optional_auction_schema(remaining, refresh):
    """Keep normal inventory rank cleanup working even without both auction tables.

    Args:
        remaining: Optional single auction table to retain.
        refresh: Whether to rebuild previously installed auction triggers.
    """
    schemas = {"global_auction_lots": listings.SCHEMA, "lab_auction_sales": listings.BUYOUT_SCHEMA}
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        database.execute("INSERT INTO global_roles VALUES (1)")
        database.execute(BAG_SCHEMA)
        if refresh:
            for schema in schemas.values():
                database.execute(schema)
            fate.create_upgrade_schema(database)
            for table in reversed(schemas):
                if table != remaining:
                    database.execute(f"DROP TABLE {table}")
        elif remaining is not None:
            database.execute(schemas[remaining])
        fate.create_upgrade_schema(database)
        database.execute("INSERT INTO global_bag VALUES (1,1,0,9,0,1)")
        assert fate.add_upgrade(database, 1)
        database.execute("DELETE FROM global_bag WHERE guid=1")
        assert not fate.has_upgrade(database, 1)
        for (trigger,) in database.execute("SELECT sql FROM sqlite_master WHERE type='trigger'"):
            assert not any(table in trigger for table in schemas)
