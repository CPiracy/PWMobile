"""Verify the new commission entrance retains the earlier quest contract."""

import pytest
from attach_quest_attuned import Commission, connect_commission


def test_commission_keeps_the_legacy_route_and_reward():
    """Keep the old predecessor, dialogue, contact and existing single reward."""
    record = {
        "mission_id": 2055,
        "scene_class": 11,
        "prerequisite_id": 2051,
        "npc": {"data_id": 6387},
        "action": {"speak": True},
        "experience": 2,
        "silver": 3,
    }
    policy = Commission(mission_id=2055, legacy_parent=2051, story_parent=479, rank_reports=[2270, 2272, 2274, 5635])

    connect_commission(record, policy)

    assert record == {
        "mission_id": 2055,
        "scene_class": 11,
        "prerequisite_any_of": [2051, 479],
        "npc": {"data_id": 6387},
        "action": {"speak": True},
        "experience": 2,
        "silver": 3,
    }


@pytest.mark.parametrize("unexpected", [{"prerequisite_id": 2000}, {"action": {"complete_on_accept": True}}])
def test_commission_rejects_replacing_an_unknown_profile(unexpected):
    """Require the acknowledged legacy row before adding the entrance."""
    record = {"mission_id": 2055, "prerequisite_id": 2051, "action": {"speak": True}} | unexpected
    policy = Commission(mission_id=2055, legacy_parent=2051, story_parent=479, rank_reports=[2270, 2272, 2274, 5635])
    before = record.copy()

    with pytest.raises(ValueError, match="commission"):
        connect_commission(record, policy)

    assert record == before
