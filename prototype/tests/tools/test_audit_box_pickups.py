"""Check real slot availability when choosing one reward from a pickup."""

import json

import pytest
from audit_loot import report

from pwm.game.global_inventory import BagItem, BagProfile, RewardBox


@pytest.mark.parametrize(
    ("count", "slots", "level", "expected"),
    [
        (1, 1, 5, ("reachable", "missing")),
        (2, 1, 5, ("missing", "missing")),
        (2, 2, 5, ("reachable", "missing")),
        (2, 3, 5, ("reachable", "reachable")),
        (2, 3, 4, ("missing", "missing")),
    ],
)
def test_choice_leaves_surplus_boxes_in_their_slot(tmp_path, count, slots, level, expected):
    """Check both alternatives independently after one pickup of 4775."""
    manifest = {
        "catalog": {"4775": "Box", "38000": "Plan", "38100": "Other"},
        "available_targets": [[592, 9]],
        "level": level,
    }
    target = {"scene_class": 592, "server_id": 9, "victory_drop": {"item_id": 4775, "quantity": count}}
    items = {4775: BagItem(999, True, pickup_bound=True, min_level=5), 38000: BagItem(1, True), 38100: BagItem(2, True)}
    bag = BagProfile(slots, items, reward_box=RewardBox(4775, (38000, 38100), (1, 3), allow_stack=True))
    output = tmp_path / "report.json"
    report({"targets": [target]}, manifest, output, bag=bag)
    rows = json.loads(output.read_text(encoding="utf-8"))
    assert [row["status"] for row in rows] == ["reachable", *expected]


def test_table_box_uses_only_the_configured_selection_script(tmp_path):
    """Load authored rewards while taking box eligibility from the tables."""
    from pwm.game.global_item_data import backpack_from_tables

    common = (
        "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
        "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\n"
        "4775\t999\t0\t1\t5\t999\t-1\t0\t-1\t-1\n"
        "38000\t99\t0\t0\t1\t999\t-1\t0\t-1\t-1\n"
        "38100\t99\t1\t0\t1\t999\t-1\t0\t-1\t-1\n"
    )
    uses = "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n4775\t270\t-1\t0\t146\t1\t-1\n"
    (tmp_path / "CommonItem_JD.txt").write_text(common, encoding="utf-8")
    use_table = tmp_path / "UsableItem_JD.txt"
    use_table.write_text(uses, encoding="utf-8")
    selection = {
        "slots": 2,
        "items": {key: {"bound": key == "38100"} for key in ("4775", "38000", "38100")},
        "reward_box": {"item_id": 4775, "choices": [38000, 38100], "quantities": [1, 3], "allow_stack": True},
    }
    bag = backpack_from_tables(tmp_path, selection)
    box = bag.items[4775]
    assert (box.max_stack, box.min_level, box.max_level, box.pickup_bound) == (999, 5, 999, False)
    assert bag.reward_box.quantities == (1, 3)
    use_table.write_text(uses.replace("270", "271"), encoding="utf-8")
    with pytest.raises(ValueError, match="selection box"):
        backpack_from_tables(tmp_path, selection)
