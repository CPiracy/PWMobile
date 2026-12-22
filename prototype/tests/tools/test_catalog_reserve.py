"""Keep the optional rotating reserve separate from proven routes."""

from types import SimpleNamespace

import pytest
from prepare_catalog_reserve import build_reserve

from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_inventory import BagItem, BagProfile

POLICY = {
    "rotation": {"starts_at": 0, "page_size": 24, "period_seconds": 60},
    "base_price": 25,
    "per_level": 2,
    "per_class": {"1": 40},
    "prices": {"4": 90},
    "currency_rates": {"0": 1, "1": 10},
    "limit": 1,
    "min_level": 1,
}


def test_reserve_keeps_price_floors_and_spares_existing_paths():
    """Never sell a coin pack or resellable stack below its redemption value."""
    bag = BagProfile(
        5,
        {
            i: BagItem(1, True, wallet_credit=credit)
            for i, credit in enumerate([None, None, (0, 100), (1, 20), None, None], 1)
        },
    )
    rows = [
        {"item_id": i, "class_id": 1 if i == 2 else 4, "min_level": 7, "availability": {"status": state}}
        for i, state in enumerate(["reachable", "missing", "unreviewed", "missing", "missing", "excluded"], 1)
    ]
    vendor = SimpleNamespace(resale={5: (0, 99)})
    pricing = {}
    profile = build_reserve(rows, bag, vendor, POLICY, pricing=pricing)
    assert set(pricing) == set(profile["offers"])
    assert pricing["2"]["source"] == "class"
    assert pricing["2"]["level_increment"] == 14
    assert pricing["2"]["raised_by"] == []
    assert pricing["4"] == {
        "source": "manual",
        "level_increment": 0,
        "requested": 90,
        "silver": 200,
        "currency": 0,
        "rate": 1,
        "floors": {"wallet_credit": {"currency": 1, "amount": 20, "rate": 10, "silver": 200}},
        "raised_by": ["wallet_credit"],
        "price": 200,
    }
    assert pricing["5"]["source"] == "base"
    assert pricing["5"]["raised_by"] == ["resale"]
    tied = {}
    build_reserve(rows, bag, SimpleNamespace(resale={3: (1, 10), 4: (0, 200), 5: (0, 39)}), POLICY, pricing=tied)
    assert tied["3"]["raised_by"] == tied["4"]["raised_by"] == ["wallet_credit", "resale"]
    assert tied["5"]["raised_by"] == []
    all_items = build_reserve(rows, bag, vendor, dict(POLICY, scope="all"))
    assert set(all_items["offers"]) == {"1", "2", "3", "4", "5"}
    custom = build_reserve(rows, bag, vendor, dict(POLICY, scope="all", disabled_items=[2, 4]))
    assert set(custom["offers"]) == {"1", "3", "5"}
    with pytest.raises(ValueError, match="scope"):
        build_reserve(rows, bag, vendor, dict(POLICY, scope="typo"))
    assert profile["rotation"] == POLICY["rotation"]
    assert {k: v["price"] for k, v in profile["offers"].items()} == {"2": 54, "3": 100, "4": 200, "5": 99}
    assert profile["starting_silver"] == 0
    assert all(v["item_id"] == int(k) and v["min_level"] == 1 for k, v in profile["offers"].items())


@pytest.mark.parametrize(
    "change",
    [{"disabled_item": [4]}, {"base_price": True}, {"prices": {"4": 0}}, {"per_class": {"01": 3}}],
)
def test_invalid_policy_rejected_even_with_empty_selection(change):
    """Reject silent configuration errors before affected goods enter rotation.

    Args:
        change: Malformed operator override.
    """
    with pytest.raises(ValueError):
        build_reserve([], BagProfile(1, {}), SimpleNamespace(resale={}), POLICY | change)


def test_reserve_rounds_up_only_after_applying_all_silver_floors():
    """Convert to the actual virtual tender without undercutting a resale floor."""
    rows = [{"item_id": i, "class_id": 1, "min_level": 7, "availability": {"status": "missing"}} for i in [3, 4, 5]]
    bag = BagProfile(5, {i: BagItem(1, True) for i in (3, 4, 5)})
    vendor = SimpleNamespace(resale={4: (0, 101), 5: (0, 100)})
    policy = POLICY | {"currencies": {"4": 20, "5": 20}, "currency_rates": {"0": 1, "20": 10}}
    report = {}
    shop = parse_common_limit_shop(build_reserve(rows, bag, vendor, policy, pricing=report), bag)
    assert shop.starting_zhenbao_coin == 0
    assert [(o.currency, o.price) for o in shop.offers.values()] == [(0, 54), (20, 11), (20, 10)]
    assert report["4"]["raised_by"] == ["resale"]
    assert report["4"]["silver"] == 101 and report["4"]["rate"] == 10
    assert report["4"]["currency"] == 20 and report["4"]["price"] == 11
    for changes in ({"currencies": {"6": 1}}, {"currencies": {"4": False}}, {"currency_rates": {"0": 1}}):
        with pytest.raises(ValueError):
            build_reserve([], bag, vendor, policy | changes)


def test_unpriced_currency_is_not_a_cheap_item():
    """Reject missing conversion policy before publishing any offers."""
    bag = BagProfile(1, {8: BagItem(1, True, wallet_credit=(2, 100))})
    with pytest.raises(ValueError, match="currency"):
        build_reserve(
            [{"item_id": 8, "class_id": 2, "min_level": 1, "availability": {"status": "missing"}}],
            bag,
            SimpleNamespace(resale={}),
            POLICY,
        )
