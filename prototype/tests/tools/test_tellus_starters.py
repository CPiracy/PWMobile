"""Exercise profession gates on the four authored Tellus starter paths."""

import json
from pathlib import Path

import pytest
from audit_loot import report

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile

STARTERS = [(9, 110, 96568), (10, 111, 96580), (11, 112, 96592), (13, 114, 270029)]


@pytest.mark.parametrize(("profession", "quest", "weapon"), STARTERS)
def test_first_turn_in_pays_for_only_the_matching_weapon(tmp_path, profession, quest, weapon):
    profiles = Path(__file__).resolve().parents[3] / "experiments/mission_profiles"
    missions = json.loads((profiles / "lab-global-17990-tellus-starters.json").read_bytes())
    point = missions[0]["action"]["position"]
    npc = missions[0]["turn_in_npc"]["position"]
    scene = Scene(592, tuple(point), npcs=(SceneNpc(1, 22501, tuple(npc), 1, 2), SceneNpc(2, 22505, tuple(npc), 1, 2)))
    shop = {
        "shop_id": 8,
        "scene_class": 592,
        "npc_data_id": 22505,
        "radius": 5,
        "starting_balances": {"0": 0},
        "offers": {
            str(i): {
                "item_id": item,
                "buy_currency": 0,
                "buy_price": 50,
                "sell_currency": 0,
                "sell_price": 0,
                "profession": job,
            }
            for i, (job, _, item) in enumerate(STARTERS)
        },
    }
    bag = BagProfile(1, {item: BagItem(1, True) for _, _, item in STARTERS})
    manifest = {
        "catalog": {str(item): str(item) for item in bag.items},
        "level": 1,
        "profession": profession,
        "available_shops": [8],
        "available_missions": [mid for _, mid, _ in STARTERS],
        "walk_routes": [[[92, 298.3, 95], [92, 298.3, 94], npc]],
    }
    dest = tmp_path / "weapons.json"
    report({"targets": []}, manifest, dest, start_scene=scene, bag=bag, shop=shop, missions=missions)
    accessible = [row for row in json.loads(dest.read_bytes()) if row["status"] == "reachable"]
    assert [row["item_id"] for row in accessible] == [weapon]
    assert accessible[0]["reason"].startswith(f"Mission {quest} -> Shop 8/")
