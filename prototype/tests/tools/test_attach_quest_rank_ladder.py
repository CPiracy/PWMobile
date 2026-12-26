"""Verify that rank attachment preserves the older battle and its settlement."""

from types import SimpleNamespace

import pytest
from attach_quest_rank_ladder import bind_existing_trial, order_missions


@pytest.mark.parametrize("configured_parent", [2111, 2001])
def test_rank_attachment_adds_one_later_route(configured_parent):
    """Keep the original battle, contact and reward when opening the chapter route."""
    row = {
        "mission_id": 1970,
        "prerequisite_id": configured_parent,
        "experience": 10,
        "npc": {"data_id": 5657, "position": [1, 2, 3], "radius": 0.8},
        "action": {
            "copy_scene": {
                "min_level": 1,
                "professions": [4, 5, 7, 12],
                "scene_class": 188,
                "defeat_targets": [53005910, 53005911],
            }
        },
    }
    if configured_parent != 2111:
        with pytest.raises(ValueError, match="existing battle"):
            bind_existing_trial(row, 2111, 2245, list(range(15)))
        return

    assert bind_existing_trial(row, 2111, 2245, list(range(15))) == {
        "prerequisite_id": 2111,
        "professions": [4, 5, 7, 12],
    }
    assert row["prerequisite_any_of"] == [2111, 2245]
    assert row["experience"] == 10
    assert row["npc"]["data_id"] == 5657
    assert row["action"]["copy_scene"]["defeat_targets"] == [53005910, 53005911]
    assert row["action"]["copy_scene"]["professions"] == list(range(15))


def test_order_delays_only_forward_references_and_their_followups():
    """Keep earlier independent rules in order when adding a later predecessor."""
    definitions = {
        1: SimpleNamespace(prerequisites=(100,), access=None),
        2: SimpleNamespace(prerequisites=(1, 5), access=None),
        3: SimpleNamespace(prerequisites=(2,), access=None),
        4: SimpleNamespace(prerequisites=(1,), access=None),
        5: SimpleNamespace(prerequisites=(4,), access=None),
    }

    assert order_missions(definitions, {100}) == [1, 4, 5, 2, 3]
