"""Keep exclusive choices from becoming two ordinary acceptance branches."""

import acceptance_starts
import pytest
from test_acceptance_continuations import profile


@pytest.mark.parametrize("selected", [11, 12])
def test_scheduler_visits_only_the_saved_successor(selected):
    """Retain unrelated children while dropping the unselected choice."""
    parent = profile(10, choice=(11, 12))
    left = profile(11, npc=False, speak=True, choice_prerequisite=10)
    right = profile(12, npc=False, speak=True, choice_prerequisite=10)
    other = profile(13)
    missions = {item.mission_id: item for item in (parent, left, right, other)}
    state = ("local", 1, 41, (0.0, 0.0, 0.0), 10, "0:0")
    pending, considered = [], set()
    chosen, denied = acceptance_starts.next_continuation(
        state,
        {10: [left, right, other]},
        missions,
        pending,
        considered,
        selected_successors={10: selected},
    )
    assert chosen is other and denied == []
    assert [item.mission_id for item in pending] == [selected]
    assert considered == {11, 12, 13}
