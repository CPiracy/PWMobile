"""Exercise player purchases from the primary NPC shop with TOML additions."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.game import global_shop as shop
from pwm.game.global_inventory import BAG_SCHEMA, load_bag, parse_bag
from pwm.game.global_world_time import DAY_SECONDS, calendar

BACKPACK = {
    "slots": 1,
    "items": {"71012": {"max_stack": 10, "bound": False}, "71013": {"max_stack": 10, "bound": True}},
}
BAG = parse_bag(BACKPACK)
PROFILE = {
    "shop_id": 37,
    "scene_class": 11,
    "npc_data_id": 71011,
    "radius": 4,
    "starting_balances": {"0": 60},
    "offers": {"1": {"item_id": 71012, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 0}},
}
OFFER = {"id": 71013, "quantity": 3, "price": 7, "currency": 0}


@pytest.mark.parametrize("period, days", [("day", 1), ("week", 7)])
def test_shop_sells_bundles_and_counts_purchases_at_world_reset(tmp_path, period, days):
    path = tmp_path / "vendor.toml"
    path.write_text(f"""[game]
day_start = "05:30"
week_start = 4

[economy.shop.0]
id = 71013
quantity = 3
price = 7
currency = 0
limit = 2
period = "{period}"
""")
    settings = ConfigFiles.load([path]).model
    assert ConfigFiles.create(tmp_path / "roundtrip.toml", settings).model == settings
    vendor = shop.parse_shop(PROFILE, BAG, offers=settings.economy.shop)
    assert vendor.resale == {71012: (0, 0)}
    role = {"id": 1, "level": 1, "profession": 0}
    start = 5 * 3600 + 1800
    boundary = start + days * DAY_SECONDS
    with calendar(settings.game), closing(sqlite3.connect(":memory:")) as database:
        database.execute(BAG_SCHEMA)
        database.execute(shop.DAILY_PURCHASE_SCHEMA)
        shop.initialize_wallet(database, vendor.starting_balances)

        def buy(now, bundles):
            return vendor.buy(database, role, BAG, 37, 0, bundles, account_id="buyer", clock=lambda: now)

        assert buy(start, 2).balance == 46
        assert buy(boundary - 1, 1) is None
        assert buy(boundary, 2) is None
        assert buy(boundary, 1).balance == 39
        assert load_bag(database, 1)[0].quantity == 9


@pytest.mark.parametrize("fields", [{"currency": -1}, {"period": "week"}])
def test_shop_rejects_negative_currency_and_period_without_limit(fields):
    with pytest.raises(ValueError):
        Settings.model_validate({"economy": {"shop": {2: OFFER | fields}}})


@pytest.mark.parametrize("slot, fields", [(1, {}), (2, {"id": 71012}), (80, {}), (2, {"id": 99}), (2, {"currency": 1})])
def test_shop_rejects_conflicting_or_unavailable_offers(slot, fields):
    offers = Settings.model_validate({"economy": {"shop": {slot: OFFER | fields}}}).economy.shop
    with pytest.raises(ValueError, match="economy.shop"):
        shop.parse_shop(PROFILE, BAG, offers=offers)


def test_shop_requires_vendor_when_offers_are_configured():
    offers = Settings.model_validate({"economy": {"shop": {2: OFFER}}}).economy.shop
    with pytest.raises(ValueError, match="economy.shop"):
        shop.parse_shop(None, BAG, offers=offers)


def test_toml_only_catalog_settles_over_tcp():
    """Use a configured NPC and wallet with the whole primary catalog supplied by TOML."""
    case = fixture.GlobalGameTest()
    case.setUp()
    npc = fixture.SceneNpc(37, 71011, fixture.SPAWN, 1, 0)
    scene = fixture.Scene(11, fixture.SPAWN, npcs=(npc,))

    def factory(world, *args, **kwargs):
        world.settings = Settings.model_validate({"economy": {"shop": {0: OFFER | {"limit": 2}}}})
        return fixture.GlobalGameServer(world, *args, **kwargs)

    try:
        with case.serve(scene, bag=BACKPACK, shop=PROFILE | {"offers": {}}, game_factory=factory) as (web, game):
            _, ticket = case.ticket(web, fixture.TEST_KEY)
            with case.connect(game, ticket) as client:
                case.take(client, 10003)
                role = case.create(client, "BundleBuyer")
                case.read_scene(client, role)
                client.send(10276, fixture.integer(1, 1))
                case.take(client, 10870)
                case.take(client, 11606)
                assert case.take(client, 12432) == {1: role, 10: 60}
                case.flush_commands(client)
                order = fixture.integer(1, 37) + fixture.integer(2, 0)
                client.send(shop.SHOP_BUY, order + fixture.integer(3, 2))
                stack = dict(fixture.scalar_fields(case.take(client, 10408)[3]))
                assert (stack[1], stack[4]) == (71013, 6)
                assert case.take(client, 12432) == {1: role, 10: 46}
                client.send(shop.SHOP_BUY, order + fixture.integer(3, 1))
                case.flush_commands(client)
    finally:
        case.doCleanups()
