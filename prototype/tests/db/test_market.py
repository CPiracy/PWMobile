"""Exercise the full lifetime of a listing in SQLAlchemy world sessions."""

from contextlib import contextmanager
from pathlib import Path

from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db.accounts import Accounts
from pwm.db.market import DealRecord, LotRecord, MarketRecord, open_owner
from pwm.db.transaction import transaction
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, add_items, load_bag
from pwm.game.global_mail import claim, inbox, initialize_mail
from pwm.game.global_market import (
    GOLD_INGOTS,
    MarketItem,
    MarketProfile,
    approve,
    close_market,
    due_deals,
    initialize_market,
    load_deals,
    load_lots,
    open_market,
    purchase_from_engine,
    reserve,
)
from pwm.game.global_shop import SILVER_COIN, WALLET_SCHEMA, wallet_balance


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


def test_disabled_market_preserves_pending_payout_and_unsold_escrow(tmp_path):
    """Suspend and restore the local catalogue without losing its accepted sale or open lot.

    Args:
        tmp_path: Disposable directory for a persistent synthetic world.
    """
    examples = Path(__file__).parents[2] / "config/examples"
    files = ConfigFiles.load([examples / "virtual-trade-test.toml", examples / "synthetic-acceptance-test.toml"])
    mask = tmp_path / "synthetic.bin"
    mask.write_bytes(b"synthetic")
    path = tmp_path / "market.db"
    _, args = parse_options(
        ["--game-send-mask-file", str(mask)],
        database=path,
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    scene, options = game_options(args)
    item = 974301
    options["bag"]["items"][str(item)] = {"max_stack": 1, "bound": False}
    catalog = options.pop("market")
    catalog["items"] = {
        str(item): {"quota": 1, "currency": GOLD_INGOTS, "price_min": 2, "price_max": 40, "price_step": -1}
    }
    catalog["approval_delay_seconds"] = 60
    now = 3600

    @contextmanager
    def serve(market):
        """Reopen the same local world with the selected catalogue and clock.

        Args:
            market: Authored catalogue or None while the feature is disabled.
        """
        with LocalWorldServer(
            path, port=0, settings=files.model, accounts={"seller": "x" * 32, "buyer": "y" * 32}
        ) as world:
            world.clock = lambda: now
            with GlobalGameServer(world, 0, scene, market=market, **options) as game:
                yield world, game

    with serve(catalog) as (world, game):
        seller = game.create_role("seller", "Vendor", {2: 0, 3: 1}, [])["id"]
        buyer = game.create_role("buyer", "Buyer", {2: 0, 3: 1}, [])["id"]
        assert game.grant_item("seller", seller, item, 2)
        with world.transaction(write=True) as db:
            guids = [stack.guid for stack in load_bag(db, seller).values()]
            stall = open_market(db, seller, "Local supplies", quota=7)
            first, unsold = [reserve(db, game.market.catalog, seller, guid, 3, 1, now).lot for guid in guids]
        _, sale = purchase_from_engine(
            world.account_store,
            game.market.catalog,
            buyer,
            stall.id,
            first.guid,
            1,
            world.clock,
            is_open=game.market.is_open,
        )
        assert sale.payout is None
        assert sale.balance == 62

    now = 3659
    with serve(None) as (world, game):
        assert game.market is None
        with world.transaction() as db:
            assert load_lots(db, stall.id) == [unsold]
            assert load_deals(db, stall.id) == [sale.deal]
            assert wallet_balance(db, buyer, GOLD_INGOTS, 65) == sale.balance
            assert not due_deals(db, now)
        now = 3660
        with world.transaction() as db:
            assert due_deals(db, now) == [sale.deal.id]
            assert not inbox(db, seller, now)

    with serve(catalog | {"approval_delay_seconds": 0}) as (world, game):
        game.settle_market_deals(now)
        now += 1
        game.settle_market_deals(now)
        with world.transaction(write=True) as db:
            (payout,) = inbox(db, seller, now)
            assert payout.bound_ingots == sale.deal.proceeds
            assert not due_deals(db, now)
            assert load_lots(db, stall.id) == [unsold]
            (returned,) = close_market(db, seller, now)
            assert close_market(db, seller, now) is None
            assert claim(db, seller, returned.guid, now, game.bag, {})
            assert [(stack.item_id, stack.quantity) for stack in load_bag(db, seller).values()] == [(item, 1)]
            assert wallet_balance(db, buyer, GOLD_INGOTS, 65) == sale.balance
