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

        shop["offers"]["56"]["min_level"] = 2
        stats = {"1:0": dict(max_hp=10, max_mp=5, strength=1, dexterity=1, magic=1, vitality=1)}
        levels = {"1": {"exp_required": 15, "stat_increases_by_profession": {"1": {"max_hp": 1}}}}
        profile = {"automatic": {"max_auto_level": 2, "server_level": 2, "levels": levels}}
        for xp, expected in [(0, "missing"), (7, "reachable")]:
            if xp:
                target["experience"] = xp
            report(
                combat,
                manifest,
                output,
                start_scene=scene,
                bag=bag,
                shop=shop,
                progression=profile,
                starting_stats=stats,
            )
            trained = json.loads(output.read_text(encoding="utf-8"))[1]
            assert trained["status"] == expected
            if xp:
                assert "3 victories" in trained["reason"]

        shop["resale"]["6000"]["price"] = 0
        report(
            combat,
            dict(manifest, visit_times=[86400]),
            output,
            start_scene=scene,
            bag=bag,
            shop=shop,
            progression=profile,
            starting_stats=stats,
            daily_sign_in={"starts_at": 86400, "rewards": [{"silver": 5}]},
        )
        assert "level 2 -> Sign-in day 1" in json.loads(output.read_text(encoding="utf-8"))[1]["reason"]
