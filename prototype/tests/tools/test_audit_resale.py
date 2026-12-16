"""Check purchases funded by repeatable loot on one walk to a vendor."""

import json

import pytest
from audit_loot import report

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile


@pytest.mark.parametrize(
    ("slots", "price", "routes", "status"),
    [
        (2, 1, [[[1, 0, 0], [2, 0, 0]]], "reachable"),
        (1, 1, [[[1, 0, 0], [2, 0, 0]]], "missing"),
        (2, 0, [[[1, 0, 0], [2, 0, 0]]], "missing"),
        (2, 1, [[[1, 0, 0]]], "missing"),
        (2, 1, [[[-1, 0, 0]], [[1, 0, 0], [2, 0, 0]]], "missing"),
    ],
)
def test_one_walk_funds_an_independent_purchase(tmp_path, slots, price, routes, status):
    """Three two-unit pickups need two slots and pay for a five-coin purchase."""
    scene = Scene(592, (0, 0, 0), npcs=(SceneNpc(6667, 22964, (0, 0, 0), 1, 2), SceneNpc(6001, 612, (3, 0, 0), 1, 2)))
    target = {"scene_class": 592, "server_id": 6667, "hp": 1, "victory_drop": {"item_id": 6000, "quantity": 2}}
    target["shared_respawn_ms"] = 1000
    combat = {
        "attacks": [{"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 6, "cooldown_ms": 1000}],
        "targets": [target],
    }
    bag = BagProfile(slots, {6000: BagItem(4, True, pickup_bound=True), 6202: BagItem(1, False)})
    manifest = {
        "catalog": {"6000": "Healing", "6202": "Juice"},
        "level": 1,
        "profession": 1,
        "available_shops": [91],
        "walk_routes": routes,
    }
    shop = {
        "shop_id": 91,
        "scene_class": 592,
        "npc_data_id": 612,
        "radius": 1,
        "starting_balances": {"0": 0},
        "resale": {"6000": {"currency": 0, "price": price}},
        "offers": {"56": {"item_id": 6202, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 1}},
    }
    output = tmp_path / "report.json"
    report(combat, manifest, output, start_scene=scene, bag=bag, shop=shop)
    row = json.loads(output.read_text(encoding="utf-8"))[1]
    assert row["status"] == status
    if status == "reachable":
        assert "3 pickups" in row["reason"]
        assert "sell 6 x 6000" in row["reason"]
        assert "Shop 91/56" in row["reason"]
