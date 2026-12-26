"""Verify the next-day report is opened by the actual previous challenge."""

import pytest
from attach_quest_mirror_wait import add_mirror_wait


@pytest.mark.parametrize("challenge", [True, False])
def test_next_day_requires_the_completed_final_challenge(challenge):
    """Keep the automatic admission behind a distinct private combat objective."""
    contact = {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8}
    action = {"copy_scene": {"defeat_targets": [50, 51], "min_level": 80}} if challenge else {"speak": True}
    final = {"scene_class": 11, "npc": contact, "mission_id": 5106, "action": action}
    rewards = {"experience": 323460, "silver": 60000, "items": [{"item_id": 36000, "quantity": 1}]}

    if not challenge:
        with pytest.raises(ValueError, match="challenge"):
            add_mirror_wait(final, 5108, 80, rewards)
        return

    timer = add_mirror_wait(final, 5108, 80, rewards)
    assert final["auto_accept_next"] == 5108
    assert timer["prerequisite_id"] == 5106
    assert timer["action"] == {"next_world_reset": True}
    assert final["action"]["copy_scene"]["min_level"] == 80
    assert timer["items"] == rewards["items"]
