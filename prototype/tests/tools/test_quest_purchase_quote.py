"""Verify that a configured shop offer stays separate from a settled quest route."""

from dataclasses import replace

import pytest
from quest_profile_balance import path_resources
from quest_purchase_quote import PurchaseContext

from pwm.config.quests import ItemOperationTarget
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_missions import MissionProfile
from pwm.game.global_shop import BOUND_INGOTS, SILVER_COIN, Offer, Shop


@pytest.fixture
def delivery():
    """Model the barrier's ordinary turn-in on a separate map from its vendor."""
    operation = ItemOperationTarget(kind="deliver", item_id=2303, count=3, source_id=9014)
    return MissionProfile(6, 4233, None, None, None, 10, None, silver=900, item_operation=operation)


@pytest.fixture
def shop():
    """Provide one two-piece silver lot at a mounted vendor with role gates."""
    vendor = SceneNpc(52, 9042, (10, 4, 8), 0, 0)
    scene = Scene(11, (10, 4, 8), npcs=(vendor,))
    offer = Offer(2303, SILVER_COIN, 11, min_level=20, profession=1, quantity=2)
    shop = Shop(8, 11, 9042, 2, {SILVER_COIN: 0, BOUND_INGOTS: 0}, {8: {7: offer}}, {}, False)
    return PurchaseContext(shop=shop, scenes={11: scene})


@pytest.fixture
def bag():
    """Provide bound construction materials with a finite stack size."""
    return BagProfile(4, {2303: BagItem(20, True)})


def test_quote_prices_whole_lots_without_funding_the_history(delivery, shop, bag):
    """Cover the exact shortage from two lots and preserve the original deficit."""
    prior = MissionProfile(6, 4232, None, None, None, 1, None, silver=12)
    start = {
        "items": {},
        "silver": 10,
        "level": 20,
        "scene_class": 11,
        "position": (12, 4, 8),
        "scene_acknowledged": True,
    }
    report = path_resources([prior, delivery], 1, bag, snapshot=start, purchase_context=shop)
    assert report["first_unfunded_operation"] == {
        "mission_id": 4233,
        "kind": "item",
        "item_id": 2303,
        "need": 3,
        "available": 0,
    }
    assert report["required_items"] == {2303: 3}
    assert report["fees"] == 0
    quote = report["purchase_offer"]
    assert quote["mission_id"] == 4233 and quote["item_id"] == 2303
    assert (quote["shortage"], quote["lots"], quote["units_per_lot"], quote["units_received"]) == (3, 2, 2, 4)
    assert (quote["currency_id"], quote["price_per_lot"], quote["total_price"]) == (SILVER_COIN, 11, 22)
    assert quote["wallet"] == {"at_snapshot": 10, "at_modeled_shortfall": 22, "covers_price": True}
    assert quote["eligibility"] == {
        "minimum_level": 20,
        "required_profession": 1,
        "level_at_snapshot_meets_minimum": True,
        "scene_acknowledged_at_snapshot": True,
        "near_vendor_at_snapshot": True,
    }
    assert quote["vendor"] == {
        "shop_id": 8,
        "offer_index": 7,
        "scene_class": 11,
        "npc_data_id": 9042,
        "radius": 2,
        "positions": [(10, 4, 8)],
    }
    assert quote["bound"] is True


@pytest.mark.parametrize(
    "start_updates, expected_wallet, expected_level, expected_nearby",
    [
        ({}, None, None, None),
        ({"silver": 11, "level": 19, "scene_class": 11, "position": (13, 4, 8)}, False, False, False),
        ({"silver": 22, "level": 20, "scene_class": 6}, True, True, False),
    ],
)
def test_quote_distinguishes_known_and_unknown_purchase_conditions(
    delivery,
    shop,
    bag,
    start_updates,
    expected_wallet,
    expected_level,
    expected_nearby,
):
    """Keep unknown wallet, level and position separate from explicit refusals."""
    report = path_resources([delivery], 1, bag, snapshot={"items": {}, **start_updates}, purchase_context=shop)
    quote = report["purchase_offer"]
    assert quote["wallet"]["covers_price"] is expected_wallet
    assert quote["eligibility"]["level_at_snapshot_meets_minimum"] is expected_level
    assert quote["eligibility"]["near_vendor_at_snapshot"] is expected_nearby
    assert quote["eligibility"]["scene_acknowledged_at_snapshot"] is None
    assert report["first_unfunded_operation"]["mission_id"] == 4233


def test_quote_reserves_earlier_fees_and_reports_an_unacknowledged_scene(delivery, shop, bag):
    """Use the wallet after required fees and retain a supplied false scene status."""
    earlier = MissionProfile(6, 4232, None, None, None, 1, None, pay_silver=5)
    before = {
        "items": {2303: 1},
        "silver": 15,
        "level": 20,
        "scene_class": 11,
        "position": (10, 4, 8),
        "scene_acknowledged": False,
    }
    estimate = path_resources([earlier, delivery], 1, bag, snapshot=before, purchase_context=shop)
    quote = estimate["purchase_offer"]
    assert quote["lots"] == 1 and quote["units_received"] == 2
    assert quote["wallet"] == {"at_snapshot": 15, "at_modeled_shortfall": 10, "covers_price": False}
    assert quote["eligibility"]["near_vendor_at_snapshot"] is True
    assert quote["eligibility"]["scene_acknowledged_at_snapshot"] is False


@pytest.mark.parametrize(
    "reason",
    ("currency", "quota", "role", "vendor", "delivery", "acceptance", "too_many_lots", "no_shortage", "no_item"),
)
def test_quote_excludes_unproved_sources_and_unrelated_activities(delivery, shop, bag, reason):
    """Require the ordinary mounted cash offer for this precise delivery debit."""
    start = {"items": {2303: 2}, "silver": 22}
    profession = 1
    offer = shop.shop.catalogs[8][7]
    if reason == "currency":
        offer = replace(offer, buy_currency=BOUND_INGOTS)
    elif reason == "quota":
        offer = replace(offer, daily_limit=30)
    elif reason == "role":
        profession = 2
    elif reason == "vendor":
        shop = replace(shop, scenes={11: replace(shop.scenes[11], npcs=())})
    elif reason == "delivery":
        shop = replace(shop, delivery="mail")
    elif reason == "acceptance":
        delivery = replace(delivery, entry_cost=((2303, 3),))
    elif reason == "too_many_lots":
        delivery = replace(delivery, item_operation=delivery.item_operation.model_copy(update={"count": 3002}))
    elif reason == "no_shortage":
        start["items"][2303] = 3
    elif reason == "no_item":
        offer = replace(offer, item_id=6302)
    shop = replace(shop, shop=replace(shop.shop, catalogs={8: {7: offer}}))
    report = path_resources([delivery], profession, bag, snapshot=start, purchase_context=shop)
    assert "purchase_offer" not in report
    if reason != "no_shortage":
        assert report["first_unfunded_operation"]["item_id"] == 2303
