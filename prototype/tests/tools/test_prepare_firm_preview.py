"""Verify the display-only fixture without any release files."""

import pytest
from prepare_firm_preview import firm_preview

from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.system_market import parse_system_market


@pytest.fixture
def options():
    """Provide an authored market with four groups and a long second group."""
    groups = {1: range(1101, 1121), 2: range(1201, 1283), 3: (1301,), 4: (1401,)}
    return {
        "bag": BagProfile(
            4, {item: BagItem(1, False, firm_buy_type=str(group)) for group, items in groups.items() for item in items}
        ),
        "system_market": {"page_size": 10, "firm_items": [item for items in groups.values() for item in items]},
    }


def test_firm_preview_preserves_references_with_authored_prices(options):
    """Apply the acceptance sizes, preserve stock order and leave one category empty."""
    preview = firm_preview(options)
    catalog = parse_system_market(preview, options["bag"])
    assert catalog.categories == {
        "1": tuple(range(1101, 1118)),
        "2": (1201, 1202),
        "3": (),
        "4": (1401,),
    }
    assert preview["native_prices"] == {
        **{str(item): item - 1000 for item in range(1101, 1118)},
        "1201": 201,
        "1202": 202,
        "1401": 401,
    }
    assert catalog.page("1", 3).items == (1117,)
    assert catalog.page("3", 1).items == ()
    assert len(options["system_market"]["firm_items"]) == 104


def test_http_only_profile_serves_all_eighty_two_items_with_eight_per_page(options):
    """Keep the wider authored assortment on the separate HTTP interface."""
    profile = firm_preview(options, http_only=True)
    catalog = parse_system_market(profile, options["bag"])
    assert catalog.firm_packet is None
    assert catalog.page_size == 8
    assert catalog.page("2", 11).page_count == 11
    assert catalog.page("2", 11).items == (1281, 1282)
    with pytest.raises(ValueError):
        catalog.page("2", 12)


@pytest.mark.parametrize("paid_profile", ("test_recharges", "recharge_catalog"))
def test_preview_rejects_recharge_enabled_profiles(options, paid_profile):
    """Reject preparation when inputs enable a recharge lane."""
    options[paid_profile] = True
    with pytest.raises(ValueError, match="recharge"):
        firm_preview(options)


def test_preview_requires_enough_stock_for_each_nonempty_group(options):
    """Report which source group cannot fill the requested acceptance layout."""
    options["system_market"]["firm_items"] = [1101, 1201, 1202, 1401]
    with pytest.raises(ValueError, match="category 1"):
        firm_preview(options)
