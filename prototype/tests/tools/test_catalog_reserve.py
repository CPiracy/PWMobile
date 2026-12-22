"""Keep the optional rotating reserve separate from proven routes."""

from types import SimpleNamespace

import pytest
from prepare_catalog_reserve import build_reserve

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
    profile = build_reserve(rows, bag, vendor, POLICY)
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
