"""Verify the authored F3 copy admissions without requiring installed game resources."""

from pathlib import Path

import pytest

from pwm.config.base import read_profile_document
from pwm.game.global_missions import parse_mission

PACK = Path(__file__).parents[2] / "config" / "acceptance" / "quest-travel-passages.toml"
CONTACT = {"data_id": 26001, "position": [1.25, 2.5, 0.25], "radius": 0.35}
RETURN = [2.25, 2.5, 0.25]


@pytest.mark.parametrize(
    ("key", "prior", "source", "copy", "level", "requires_return"),
    [
        (3216, 3215, 34, 325, 105, False),
        (3220, 3219, 34, 326, 105, False),
        (3278, 3277, 11, 340, 115, False),
        (3382, 3381, 6, 391, 208, False),
        (3437, 3436, 346, 399, 119, True),
        (3438, 3437, 346, 400, 119, False),
        (4344, 4343, 213, 478, 250, False),
    ],
)
def test_travel_passage_keeps_its_checked_source_and_report(key, prior, source, copy, level, requires_return):
    """Compile each explicit admission with its actual server condition and return policy.

    Args:
        key: Expected mission identifier.
        prior: Expected earlier paid mission.
        source: Public scene where this profile offers the passage.
        copy: Expected private destination.
        level: Minimum level from the matched numeric source.
        requires_return: Whether the portal activation requires a grounded exit.
    """
    from attach_quest_travel_passages import Pack, travel_mission

    item = next(leg for leg in Pack.model_validate(read_profile_document(PACK)).legs if leg.mission_id == key)
    rule = parse_mission(travel_mission(item, CONTACT, RETURN if requires_return else None), None)
    assert (rule.prerequisites, rule.scene_class, rule.arrival_scene, rule.access.min_level) == (
        (prior,),
        source,
        copy,
        level,
    )
    assert rule.npc.data_id == 26001
    if requires_return:
        assert rule.turn_in_npc == rule.npc
        assert rule.arrival_return_area.position == tuple(RETURN)
    else:
        assert rule.turn_in_npc is None
        assert rule.arrival_return_area is None
    assert rule.turn_in_on_return is requires_return
