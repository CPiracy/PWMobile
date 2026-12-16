"""Exercise NPC purchases when the shop uses the world mailbox."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture
from test_shop_settings import BACKPACK, BAG, OFFER, PROFILE

from pwm.config.models import Settings
from pwm.game import global_shop as shop
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_inventory import BAG_SCHEMA, load_bag
from pwm.game.global_mail import MAIL_UPDATE, inbox, initialize_mail


def test_shop_sends_one_bound_bundle_after_charging():
    """Publish a letter after a TCP purchase and reject another order over the limit."""
    case = fixture.GlobalGameTest()
    case.setUp()
    npc = fixture.SceneNpc(37, 71011, fixture.SPAWN, 1, 0)
    scene = fixture.Scene(11, fixture.SPAWN, npcs=(npc,))

    def factory(world, *args, **kwargs):
        """Enable purchase delivery before server initialization."""
        economy = {"shop": {0: OFFER | {"limit": 2}}, "delivery": {"purchase": "mail"}}
        world.settings = Settings.model_validate({"economy": economy})
        return fixture.GlobalGameServer(world, *args, **kwargs)

    try:
        with case.serve(scene, bag=BACKPACK, shop=PROFILE | {"offers": {}}, game_factory=factory) as (web, game):
            _, ticket = case.ticket(web, fixture.TEST_KEY)
            with case.connect(game, ticket) as client:
                case.take(client, 10003)
                role = case.create(client, "BundleBuyer")
                case.read_scene(client, role, config={587: 0, 2147: 1})
                client.send(10276, fixture.integer(1, 1))
                case.take(client, 10870)
                case.take(client, 11606)
                assert case.take(client, 12432)[10] == 60
                case.flush_commands(client)
                order = fixture.integer(1, 37) + fixture.integer(2, 0)
                client.send(shop.SHOP_BUY, order + fixture.integer(3, 2))
                assert case.take(client, 12432) == {1: role, 10: 46}
                stack = dict(fixture.scalar_fields(case.take(client, MAIL_UPDATE)[16]))
                assert (stack[1], stack[3], stack[4]) == (71013, 1, 6)
                client.send(shop.SHOP_BUY, order + fixture.integer(3, 1))
                case.flush_commands(client)
                with web.transaction() as db:
                    assert not load_bag(db, role)
                    assert len(inbox(db, role, int(web.clock()))) == 1
    finally:
        case.doCleanups()


def test_mail_and_wallet_roll_back_when_limit_write_fails():
    """Leave no charge or letter if the final quota update fails."""
    settings = Settings.model_validate({"economy": {"shop": {0: OFFER | {"limit": 2}}}})
    vendor = shop.parse_shop(PROFILE, BAG, offers=settings.economy.shop)
    role = {"id": 1, "level": 1, "profession": 0}
    with closing(sqlite3.connect(":memory:")) as db:
        with db:
            db.execute(BAG_SCHEMA)
            db.execute(shop.DAILY_PURCHASE_SCHEMA)
            shop.initialize_wallet(db, vendor.starting_balances)
            initialize_mail(db)
            db.execute(
                "CREATE TRIGGER skip BEFORE INSERT ON global_shop_daily_purchases BEGIN SELECT RAISE(IGNORE); END"
            )
        with pytest.raises(sqlite3.IntegrityError), db:
            vendor.buy(
                db, role, BAG, 37, 0, 2, account_id="buyer", clock=lambda: 10, grant=ItemDelivery("mail", "Shop", 10)
            )
        assert not inbox(db, 1, 10)
        assert shop.wallet_balance(db, 1, 0, 60) == 60
