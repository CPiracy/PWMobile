"""Verify that sigil activation consumes the item collected for the preceding quest."""

import pytest
from attach_quest_sigil_timing import SigilTiming, build_sigil_quests

from pwm.game.global_missions import parse_mission, parse_missions


@pytest.mark.parametrize("item_id", [723, 730])
def test_sigil_timing_requires_the_collected_seal(item_id):
    """Keep the seal source, mandatory activation receipt, and real timer duration."""
    policy = SigilTiming(activation=5122, pickup=5121, wait=5124, seal=723, sigil=36173, level=79, seconds=86399)
    previous_row = {
        "mission_id": 5121,
        "scene_class": 11,
        "npc": {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8},
        "action": {"item_operation": {"kind": "pickup", "item_id": item_id, "count": 1, "source_id": 9125}},
        "prerequisite_id": None,
    }
    previous = parse_mission(previous_row, None)
    awards = {5122: {"experience": 323460, "silver": 1003}, 5124: {"experience": 200000}}
    if item_id != policy.seal:
        with pytest.raises(ValueError, match="collected seal"):
            build_sigil_quests(policy, previous, awards)
        return

    activated, elapsed = build_sigil_quests(policy, previous, awards)
    result = parse_missions([previous_row, activated, elapsed])
    first, second = result[5122], result[5124]
    assert first.prerequisites == (5121,)
    assert first.item_operation.kind == "deliver"
    assert first.item_operation.item_id == 36173
    assert first.item_operation.source_id == previous.turn_in_npc.data_id
    assert first.access.min_level == second.access.min_level == 79
    assert second.prerequisites == (5122,)
    assert second.countdown_seconds == 86399
    assert not second.wait_for_world_reset
    assert second.experience == 200000
