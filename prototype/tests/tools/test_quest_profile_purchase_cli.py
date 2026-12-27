"""Trace an NPC catalog quote from layered launch documents to CLI output."""

import json

import pytest
from quest_profile_balance import main, read_saved_states, route_classification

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
    assert report["profile_id"] != report["comparison"]["baseline_profile_id"]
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


LIFE_SKILLS = """
[scenario.profiles.craft]
starting_vigor = 40
min_role_level = 1
gather_level = 20
cooking_level = 20
gather_limit = 2
make_limit = 4
source = {scene_class = 11, pos_id = 22, index = 0, position = [10, 4, 8], radius = 3, vigor = 10, skill_level = 20, respawn_seconds = 3}
recipe = {item_id = 2303, material_id = 7102, material_quantity = 5, vigor = 5, skill_level = 20}

[craft.gather.22]
items = [{id = 7102, quantity = 10}]
[craft.produce.2303]
items = [{id = 2303, quantity = 5}]
"""


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        (None, (True, True, True, True)),
        ({"stages": {}, "silver": 15}, (None, None, None, None)),
        (
            {
                "stages": {},
                "silver": 15,
                "life_skill_ranks": {"2": 18, "11": 21},
                "vigor": 39,
                "made": 1,
                "gathered": 0,
            },
            (False, True, False, False),
        ),
    ],
)
def test_cli_prices_supplemental_skill_outputs_without_inventing_saved_balances(tmp_path, capsys, saved, expected):
    """Compare independent skill, quota and energy checks at a real delivery shortfall."""
    profile = tmp_path / "main.toml"
    (tmp_path / "mask.bin").write_bytes(b"\x00")
    profile.write_text(
        BASE.replace("slots = 6", "slots = 6\nitems.7102 = {bound = false, max_stack = 50}").replace(
            "count = 1,", "count = 20,"
        )
        + SHOP
        + LIFE_SKILLS,
        encoding="utf-8",
    )
    flags = ["--profile", str(profile), "--target", "4233", "--model", "1:0"]
    if saved is not None:
        role = tmp_path / "saved.json"
        role.write_text(json.dumps({"1:0": saved}), encoding="utf-8")
        flags.extend(["--saved-state", str(role)])
    main(flags)
    row = json.loads(capsys.readouterr().out)["target_histories"]["models"]["1:0"]["4233"]
    costs = row["resource_estimate"]
    assert costs["first_unfunded_operation"]["need"] == 20
    assert costs["purchase_offer"]["total_price"] == 220
    production = costs["craft_offer"]
    assert production["units_received"] == 20 and production["batches"] == 4
    (node,) = production["gathering"]
    assert node["minimum_wait_seconds"] == 3 and node["actions"] == 2 and node["total_vigor"] == 40
    assert (
        node["skill"]["rank_sufficient"],
        production["skill"]["rank_sufficient"],
        node["vigor_sufficient"],
        production["quota_sufficient"],
    ) == expected
    assert route_classification(row) == "example_needs_resources"


@pytest.mark.parametrize(
    "fields",
    [{"vigor": True}, {"made": -1}, {"gathered": 1.5}, {"life_skill_ranks": {"11": -1}}, {"life_skill_ranks": []}],
)
def test_reject_inconsistent_saved_life_skills(tmp_path, fields):
    """Reject invalid action counters or ranks before projecting a saved role."""
    role = tmp_path / "saved.json"
    role.write_text(json.dumps({"1:0": {"stages": {}, **fields}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid saved"):
        read_saved_states(role)
