"""Exercise multi-file market configuration, packaged Protobuf and ORM recovery over TCP."""

from functools import partial

import pytest
import test_global_game as fixture
from sqlalchemy import select

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.db.mail import Letter
from pwm.db.market import DealRecord, LotRecord, MarketRecord
from pwm.db.wallet import Wallet
from pwm.game.global_game import CREATE_NPC, ENTER_SCENE_OK, SELECT_ROLE, SELECT_ROLE_RESULT, SYNC_ATTRIBUTES
from pwm.game.global_inventory import RESIZE_BAG, add_items
from pwm.game.global_mail import MAIL_UPDATE
from pwm.game.global_market import GOLD_INGOTS, open_market, reserve
from pwm.protocol.catalog import command_type
from pwm.protocol.global_market_wire import BUY_MARKET_ITEM, GET_MARKET, MARKET_INFO, MY_MARKET_INFO
from pwm.protocol.global_wire import LOGIN_RESULT


@pytest.fixture
def configured_stall(tmp_path, commission, delay):
    """Build a restartable Riverside world from three TOML inputs.

    Args:
        tmp_path: Isolated world database and settings directory.
        commission: Fraction kept by the market on sale.
        delay: Seconds until seller delivery is eligible.

    Returns:
        The TCP test harness and a server context factory sharing its database.
    """
    materials = tmp_path / "materials.toml"
    materials.write_text(
        """[scenario.profiles.bag]
slots = 2
items.2301 = {max_stack = 10, bound = false}

[scenario.profiles.market.items.2301]
quota = 10
currency = 2
price_min = 100
price_max = 800
price_step = -1
""",
        encoding="utf-8",
    )
    stall = tmp_path / "riverside.toml"
    stall.write_text(
        f"""[scenario.profiles.market]
scene_class = 11
npc_data_id = 612
radius = 2
seller_quotas.1 = 60
open_windows = [[0, 1440]]
offset_minutes = 0
slots = 2
listing_tax = 10
starting_balances = {{0 = 200000, 2 = 300}}
approval_delay_seconds = {delay}
""",
        encoding="utf-8",
    )
    rates = tmp_path / "rates.toml"
    rates.write_text(f"economy.stall_commission = {commission}\n", encoding="utf-8")
    files = ConfigFiles.load([materials, rates, stall])
    profiles = resolve_scenario(files)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "market.db"
    scene = fixture.Scene(11, (0, 0, 0), npcs=(fixture.SceneNpc(600, 612, (0, 0, 0), 1, 0),))

    def configured(world, *args, **kwargs):
        """Install the same validated settings on each new world.

        Args:
            world: HTTP server owning the SQLite engine.
            *args: Game listener arguments.
            **kwargs: Game profile options for this fixture.

        Returns:
            A game server configured with the typed economy and resolved profiles.
        """
        world.settings = files.model
        return fixture.GlobalGameServer(world, *args, **kwargs)

    return case, partial(
        case.serve, scene, bag=profiles["game_bag"], market=profiles["game_market"], game_factory=configured
    )


@pytest.mark.parametrize("commission,delay,proceeds", [(0.10, 0, 180), (0.25, 0, 150), (0.25, 3600, 150)])
def test_purchase_survives_tcp_replay_after_restart(configured_stall, commission, delay, proceeds):
    """Replay the same typed order after restarting both servers on the saved database.

    Args:
        configured_stall: Harness and server factory for the chosen market rules.
        commission: Configured fraction shown as a whole percent on the wire.
        delay: Configured wait before delivery.
        proceeds: Expected seller payment after the configured commission.
    """
    case, start = configured_stall

    def receive(client, opcode):
        """Decode the expected TCP frame using the packaged command descriptor.

        Args:
            client: Connected buyer.
            opcode: Expected response identifier.

        Returns:
            The decoded Protobuf message.
        """
        return command_type(opcode).FromString(case.take_body(client, opcode))

    def enter(client, existing=None):
        """Create or resume the buyer and wait for the initial wallet state.

        Args:
            client: New game connection for the second account.
            existing: Saved buyer ID to select after restart.

        Returns:
            The character ID selected on this connection.
        """
        case.take(client, LOGIN_RESULT)
        if existing is None:
            role = case.create(client, "Buyer")
        else:
            role = existing
            client.send(SELECT_ROLE, command_type(SELECT_ROLE)(f1=role).SerializeToString())
            case.take(client, SELECT_ROLE_RESULT)
        case.read_scene(client, role, config={587: 0, 2147: 1})
        client.send(ENTER_SCENE_OK, command_type(ENTER_SCENE_OK)(f1=1).SerializeToString())
        for code in (CREATE_NPC, CREATE_NPC, RESIZE_BAG):
            case.take(client, code)
        assert receive(client, SYNC_ATTRIBUTES).f12 == (300 if existing is None else 100)
        return role

    with start() as (web, game):
        seller = game.create_role("local", "Seller", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            stand = open_market(db, seller, "Supply", quota=game.market.seller_quotas[seller])
            stack = add_items(db, seller, game.bag, 2301, 2)[0]
            lot = reserve(db, game.market.catalog, seller, stack.guid, 100, 2, 999).lot
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            buyer = enter(client)
            case.take(client, MY_MARKET_INFO)
            client.send(GET_MARKET, command_type(GET_MARKET)(f1=seller).SerializeToString())
            listing = receive(client, MARKET_INFO)
            (offer,) = listing.f9
            assert (listing.f11, offer.f2.f2, offer.f2.f4) == (stand.id, lot.guid, 2)
            assert listing.f4 == round(commission * 100)
            order = command_type(BUY_MARKET_ITEM)(f1=listing.f11, f2=offer.f2.f2, f3=offer.f2.f4).SerializeToString()
            client.send(BUY_MARKET_ITEM, order)
            balance = receive(client, SYNC_ATTRIBUTES)
            assert (balance.f1, balance.f12) == (buyer, 100)
            receipt = receive(client, MAIL_UPDATE)
            assert (receipt.f6, receipt.f16.f1, receipt.f16.f4) == (buyer, 2301, 2)
            assert not receive(client, MARKET_INFO).f9
            case.flush_commands(client)

    with start() as (web, game):
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            enter(client, buyer)
            assert receive(client, MAIL_UPDATE) == receipt
            case.take(client, MY_MARKET_INFO)
            client.send(BUY_MARKET_ITEM, order)
            case.flush_commands(client)

        with web.transaction() as db:
            deal = db.scalars(select(DealRecord)).one()
            assert (deal.buyer_id, deal.lot_id, deal.total, deal.proceeds) == (buyer, lot.id, 200, proceeds)
            assert db.get(LotRecord, lot.id).listed == 0
            assert db.get(MarketRecord, stand.id).quota == 40
            assert db.get(Wallet, (buyer, GOLD_INGOTS)).balance == 100
            delivery = db.scalars(select(Letter).where(Letter.role_id == buyer)).one()
            assert (delivery.guid, delivery.item_id, delivery.quantity) == (receipt.f1, 2301, 2)
            payout = db.scalars(select(Letter).where(Letter.role_id == seller)).one_or_none()
            assert (payout.bound_ingots if payout else None) == (None if delay else proceeds)
            assert deal.approval_due - deal.bought_at == delay
            assert (deal.approved_at is None) == bool(delay)
