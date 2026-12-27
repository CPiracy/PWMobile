"""Audit one material delivery against the active crafting and supplier rules."""

from dataclasses import replace

import pytest
from quest_profile_balance import path_resources
from quest_purchase_quote import PurchaseContext

from pwm.config.quests import ItemOperationTarget
from pwm.game.global_craft import COOKING, HERB_GATHERING, CraftProfile, GatherSource, Recipe
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_missions import MissionProfile
from pwm.game.global_shop import BOUND_INGOTS, SILVER_COIN, Offer, Shop


@pytest.fixture
def craft():
    """Mount a primary cooking recipe and a separate secondary recipe supplied by purchase."""
    source = GatherSource(92, 22, 0, (170, 302, 115), 3, 7102, 10, 10, 20, respawn_seconds=3)
    soup = Recipe(6202, 5, 7102, 5, 5, 20)
    fish = Recipe(6302, 1, 7202, 5, 5, 20)
    return CraftProfile(1000, 1, 50, 50, source, soup, additional_recipes=(fish,))


@pytest.fixture
def bag():
    """Supply ordinary stacks for both products and both raw materials."""
    return BagProfile(12, {key: BagItem(99, False) for key in (6202, 6302, 7102, 7202)})


def delivery(item=6202, count=20):
    """Build an unpriced delivery with no reward from gathering itself.

    Args:
        item: Finished product requested by the recipient.
        count: Number consumed by the ordinary delivery.

    Returns:
        An independent turn-in for the chosen item.
    """
    operation = ItemOperationTarget(kind="deliver", item_id=item, count=count, source_id=9014)
    return MissionProfile(11, 2339, None, None, None, 7, None, silver=23, item_operation=operation)


def test_gather_and_cook_keep_the_debit_and_check_both_ranks(craft, bag):
    """Report the full manual sequence without paying a quest or depleting an actual node."""
    snapshot = {
        "items": {},
        "level": 1,
        "vigor": 39,
        "gathered": 1,
        "made": 0,
        "life_skill_ranks": {COOKING: 19, HERB_GATHERING: 50},
    }
    craft = replace(craft, gather_limit=2, make_limit=4)
    result = path_resources([delivery()], 1, bag, snapshot=snapshot, craft=craft)
    assert result["first_unfunded_operation"]["need"] == 20
    assert result["required_items"] == {6202: 20}
    assert result["fees"] == 0
    quote = result["craft_offer"]
    assert (quote["batches"], quote["units_received"], quote["vigor"]) == (4, 20, 20)
    assert quote["skill"]["rank_sufficient"] is False
    assert quote["quota_sufficient"] is True
    assert quote["material"]["need"] == 20
    (source,) = quote["gathering"]
    assert (source["scene_class"], source["pos_id"], source["index"]) == (92, 22, 0)
    assert source["actions"] == 2 and source["minimum_wait_seconds"] == 3
    assert source["total_vigor"] == 40 and source["vigor_sufficient"] is False
    assert source["quota_sufficient"] is False and source["skill"]["rank_sufficient"] is True
    assert snapshot["items"] == {}


def test_recipe_prices_earlier_material_and_silver_before_the_delivery_reward(craft, bag):
    """Use only the prefix balance when pricing the cook's raw materials."""
    actor = SceneNpc(52, 9042, (10, 4, 8), 0, 0)
    scene = Scene(11, (10, 4, 8), npcs=(actor,))
    offer = Offer(7202, SILVER_COIN, 12, quantity=1)
    shop = Shop(8, 11, 9042, 2, {SILVER_COIN: 0, BOUND_INGOTS: 0}, {8: {7: offer}}, {}, False)
    market = PurchaseContext(shop=shop, scenes={11: scene})
    prior = MissionProfile(11, 2001, None, None, None, 1, None, silver=9, items=((7202, 3),))
    product = delivery(6302, 4)
    result = path_resources(
        [prior, product],
        1,
        bag,
        snapshot={"items": {6302: 1}, "silver": 134},
        craft=craft,
        purchase_context=market,
    )
    quote = result["craft_offer"]
    assert quote["batches"] == 3 and quote["vigor"] == 15
    assert quote["material"]["available"] == 3
    assert quote["material"]["need"] == 15
    supply = quote["material_purchase"]
    assert supply["shortage"] == 12 and supply["total_price"] == 144
    assert supply["wallet"]["at_modeled_shortfall"] == 143
    assert supply["wallet"]["covers_price"] is False
    assert quote["gathering"] == []
    assert quote["vigor_sufficient"] is None and quote["skill"]["rank_sufficient"] is None
    assert "purchase_offer" not in result and result["first_unfunded_operation"]["item_id"] == 6302


@pytest.mark.parametrize(("material", "gather_count"), [(0, 2), (5, 1), (15, 0)])
def test_partial_inventory_uses_whole_batches_and_never_promises_a_permanently_depleted_source(
    craft, bag, material, gather_count
):
    """Known materials can reduce a quote while a nonrenewable node cannot be harvested twice."""
    craft = replace(craft, source=replace(craft.source, respawn_seconds=None))
    result = path_resources(
        [delivery()],
        1,
        bag,
        snapshot={"items": {6202: 6, 7102: material}},
        craft=craft,
    )
    quote = result["craft_offer"]
    assert quote["batches"] == 3 and quote["units_received"] == 15
    if gather_count:
        (source,) = quote["gathering"]
        assert source["actions"] == gather_count
        assert source["minimum_wait_seconds"] == (None if gather_count > 1 else 0)
        assert source["repeat_supported"] == (gather_count == 1)
    else:
        assert quote["gathering"] == []
    assert "craft_offer" not in path_resources([delivery()], 1, bag, snapshot={"items": {6202: 20}}, craft=craft)
    assert "craft_offer" not in path_resources([delivery()], 1, bag, snapshot={"items": {}})
