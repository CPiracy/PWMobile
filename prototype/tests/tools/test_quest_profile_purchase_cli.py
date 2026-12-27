"""Trace an NPC catalog quote from layered launch documents to CLI output."""

import json

import pytest
from quest_profile_balance import main, route_classification

BASE = """
[scenario.inputs]
send_mask_file = "mask.bin"

[scenario.profiles.scene]
class_id = 11
spawn = [10, 4, 8]
npcs = [{server_id = 52, data_id = 9014, position = [10, 4, 8], level = 1, force = 0}]

[scenario.profiles.starting_stats]
"1:0" = {max_hp = 100, max_mp = 50, strength = 1, dexterity = 1, vitality = 1, magic = 1}

[scenario.profiles.bag]
slots = 6
items.2303 = {bound = true, max_stack = 20}

[[scenario.profiles.quest]]
scene_class = 11
mission_id = 4232
npc = {position = [10, 4, 8], radius = 1, data_id = 9014}
turn_in_npc = {position = [10, 4, 8], radius = 1, data_id = 9014}
action = {pay_silver = 5}
experience = 0

[[scenario.profiles.quest]]
scene_class = 11
mission_id = 4233
prerequisite_id = 4232
npc = {position = [10, 4, 8], radius = 1, data_id = 9014}
turn_in_npc = {position = [10, 4, 8], radius = 1, data_id = 9014}
action = {item_operation = {kind = "deliver", item_id = 2303, count = 1, source_id = 9014}}
experience = 0
"""

SHOP = """
[scenario.profiles.shop]
shop_id = 8
scene_class = 11
npc_data_id = 9014
radius = 2
starting_balances.0 = 30
offers = {}

[economy.shop.69]
id = 2303
quantity = 1
currency = 0
price = 11
"""


@pytest.mark.parametrize("saved_silver, expected", [(15, 10), (None, None)])
def test_cli_prices_only_the_loaded_shop_and_preserves_a_missing_delivery(tmp_path, capsys, saved_silver, expected):
    """Use layered offers and reserve fixed fees while keeping saved wallet gaps unknown."""
    base, shop, saved = (tmp_path / name for name in ("base.toml", "shop.toml", "saved.json"))
    (tmp_path / "mask.bin").write_bytes(b"\x00")
    base.write_text(BASE, encoding="utf-8")
    shop.write_text(SHOP, encoding="utf-8")
    role = {
        "stages": {},
        "level": 1,
        "scene_class": 11,
        "position": [10, 4, 8],
        "scene_acknowledged": False,
        "items": {},
    }
    if saved_silver is not None:
        role["silver"] = saved_silver
    saved.write_text(json.dumps({"1:0": role}), encoding="utf-8")

    main(
        [
            "--profile",
            str(base),
            "--profile",
            str(shop),
            "--baseline-profile",
            str(base),
            "--target",
            "4233",
            "--model",
            "1:0",
            "--saved-state",
            str(saved),
        ]
    )
    report = json.loads(capsys.readouterr().out)
    current = report["target_histories"]["models"]["1:0"]["4233"]
    preceding = report["comparison"]["baseline_target_histories"]["models"]["1:0"]["4233"]
    now = current["resource_estimate"]
    assert now["first_unfunded_operation"] == {
        "mission_id": 4233,
        "kind": "item",
        "item_id": 2303,
        "need": 1,
        "available": 0,
    }
    quote = now["purchase_offer"]
    assert quote["item_id"] == 2303 and quote["bound"] is True
    assert quote["vendor"]["offer_index"] == 69 and quote["eligibility"]["near_vendor_at_snapshot"] is True
    assert quote["wallet"] == {
        "at_snapshot": saved_silver,
        "at_modeled_shortfall": expected,
        "covers_price": False if expected is not None else None,
    }
    assert quote["eligibility"]["scene_acknowledged_at_snapshot"] is False
    assert quote["total_price"] == 11 and now["fees"] == 5
    assert route_classification(current) == "example_needs_resources"
    assert "purchase_offer" not in preceding["resource_estimate"]
