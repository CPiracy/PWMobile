"""Verify that the ascension reports use raw thresholds and preserve the gates."""

import pytest
from attach_quest_ascension import build_milestones


@pytest.mark.parametrize("mentor_scene, gate_scene", [(11, 11), (11, 6)])
def test_bridge_and_reports_chain_without_ignoring_the_map(mentor_scene, gate_scene):
    """Queue compatible reports and retain a manual reception across maps."""
    guide = {"data_id": 5657, "position": [1, 2, 3], "radius": 0.8}
    bridge = {"mission_id": 8146, "scene_class": gate_scene}

    first, later = build_milestones(
        [bridge], [849, 850], {849: 265, 850: 270}, mentor_scene, guide, {849: {}, 850: {"silver": 17}}
    )

    assert first["prerequisite_id"] == 8146
    assert first["action"] == {"reach_level": 265}
    assert first["npc"] == (None if gate_scene == mentor_scene else guide)
    assert bridge.get("auto_accept_next") == (849 if gate_scene == mentor_scene else None)
    assert first["auto_accept_next"] == 850
    assert later["personal_level_report"] is True
    assert later["action"] == {"reach_level": 270}
    assert later["silver"] == 17
