"""Check complete ingredient costs along a two-material enhancement chain."""

import json

import pytest
from audit_loot import report

from pwm.game.global_inventory import BagItem, BagProfile


@pytest.mark.parametrize(
    ("slots", "repeatable", "pickup", "expected"),
    [(3, True, 1, "reachable"), (1, True, 1, "missing"), (4, False, 1, "missing"), (2, True, 3, "missing")],
)
def test_combine_accounts_for_each_stage_and_all_leftover_stacks(tmp_path, slots, repeatable, pickup, expected):
    """Make two copies of 7605 and consume another two units of 7800 for 7606."""
    manifest = {
        "catalog": {str(item): str(item) for item in (7604, 7800, 7605, 7606)},
        "available_targets": [[592, 9], [592, 10]],
    }
    sources = [
        {
            "scene_class": 592,
            "server_id": 9,
            "shared_respawn_ms": 2000,
            "victory_drop": {"item_id": 7604, "quantity": 1},
        },
        {"scene_class": 592, "server_id": 10, "victory_drop": {"item_id": 7800, "quantity": pickup}},
    ]
    if repeatable:
        sources[1]["shared_respawn_ms"] = 2000
    bag = BagProfile(slots, {int(k): BagItem(99, True, pickup_bound=True) for k in manifest["catalog"]})
    recipes = {
        "1304": {"material": 7604, "quantity": 3, "second_material": 7800, "second_quantity": 1, "product": 7605},
        "1305": {"material": 7605, "quantity": 2, "second_material": 7800, "second_quantity": 2, "product": 7606},
    }
    output = tmp_path / "report.json"
    report({"targets": sources}, manifest, output, bag=bag, item_combine=recipes)
    rows = {r["item_id"]: r for r in json.loads(output.read_text(encoding="utf-8"))}
    assert rows[7606]["status"] == expected
    if expected == "reachable":
        assert "6 pickups of 7604" in rows[7606]["reason"]
        assert "4 pickups of 7800" in rows[7606]["reason"]
        assert "Combine 1304 x2 -> Combine 1305 x1" in rows[7606]["reason"]
