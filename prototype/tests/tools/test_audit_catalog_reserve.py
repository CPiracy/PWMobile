"""Exercise the path to one rotating offer through real inventory and wallet operations."""

from dataclasses import replace

import audit_catalog_reserve
import pytest
from audit_catalog_reserve import replay
from protocol.fixture_fields import blob, integer, varint

from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_shop import parse_shop


@pytest.mark.parametrize(("level", "expected"), [(1, "reachable"), (2, "missing")])
def test_repeat_sales_and_purchase_after_three_trips(level, expected):
    """Make sure a second page uses its own window and a clean quota."""
    scene = Scene(592, (0, 0, 0), npcs=(SceneNpc(6667, 22964, (0, 0, 0), 1, 2), SceneNpc(6001, 612, (3, 0, 0), 1, 2)))
    target = {
        "scene_class": 592,
        "server_id": 6667,
        "hp": 1,
        "victory_drop": {"item_id": 6000, "quantity": 1},
        "shared_respawn_ms": 1000,
    }
    combat = {
        "attacks": [{"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 6, "cooldown_ms": 1000}],
        "targets": [target],
    }
    bag = BagProfile(1, {6000: BagItem(2, True, pickup_bound=True), 6202: BagItem(1, True), 6203: BagItem(1, True)})
    manifest = {"level": 1, "profession": 1, "available_shops": [91], "walk_routes": [[[1, 0, 0], [2, 0, 0]]]}
    vendor = parse_shop(
        {
            "shop_id": 91,
            "scene_class": 592,
            "npc_data_id": 612,
            "radius": 1,
            "starting_balances": {"0": 0},
            "offers": {"56": {"item_id": 6000, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 1}},
        },
        bag,
    )
    cfg = {
        "starting_silver": 0,
        "rotation": {"starts_at": 50, "page_size": 1, "period_seconds": 60},
        "offers": {
            str(i): {
                "item_id": i,
                "price": 5,
                "min_level": level,
                "limit": 1,
                "expires_at": -1,
                "shop_type": 2,
                "tab_type": 1,
            }
            for i in [6202, 6203]
        },
    }
    offers = parse_common_limit_shop(cfg, bag)
    rows = list(replay(scene, combat, manifest, bag, vendor, offers, 6000))
    assert [(r["item_id"], r["status"]) for r in rows] == [(6202, expected), (6203, expected)]
    assert all(row["source_type"] == "reserve" for row in rows)
    cfg["starting_zhenbao_coin"] = 0
    cfg["offers"]["6202"]["currency"] = 20
    mixed = parse_common_limit_shop(cfg, bag)
    results = {r["item_id"]: r for r in replay(scene, combat, manifest, bag, vendor, mixed, 6000)}
    assert results[6202]["status"] == "missing"
    assert ("currency 20" if level == 1 else "Offer not displayed") in results[6202]["reason"]
    assert results[6203]["status"] == expected
    if level == 1:
        assert "3 trips" in rows[0]["reason"]
        assert "page 2" in rows[1]["reason"]
    with pytest.raises(ValueError):
        list(replay(scene, combat, dict(manifest, walk_routes=[]), bag, vendor, offers, 6000))
    with pytest.raises(ValueError):
        list(replay(scene, combat, manifest, bag, vendor, replace(offers, starting_silver=5), 6000))


def test_displayed_items_preserve_packed_offer_order():
    """Pair repeated identifiers by position across compatible Protobuf encodings."""
    payload = blob(7, varint(41) + varint(40)) + integer(2, 6202) + integer(2, 6203)
    assert audit_catalog_reserve.displayed_items(payload) == {41: 6202, 40: 6203}


@pytest.mark.parametrize("indices", [[41], [41, 41], [41, 42, 43]])
def test_displayed_items_reject_ambiguous_offers(indices):
    """Fail the audit if an offer is missing or shadows another row."""
    payload = b"".join(integer(7, index) for index in indices) + integer(2, 6202) + integer(2, 6203)
    with pytest.raises(ValueError):
        audit_catalog_reserve.displayed_items(payload)
