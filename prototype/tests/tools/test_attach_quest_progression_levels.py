"""Check that each authored training range has a reachable next tier."""

import pytest
from attach_quest_progression_levels import ProgressionPack, training_budget


def pack(ranges):
    """Create a minimal progression policy with distinct training placements."""
    return ProgressionPack.model_validate(
        {
            "maximum_level": 5,
            "respawn_ms": 6000,
            "travel": {"hub": 11, "destinations": [6, 38], "radius": 1.5},
            "camps": [
                {
                    "scene_class": 11,
                    "levels": levels,
                    "health": 20,
                    "experience": 65,
                    "targets": [{"server_id": 90 + index, "data_id": 6289, "position": [2, 1, 3]}],
                }
                for index, levels in enumerate(ranges)
            ],
        }
    )


def test_training_budget_uses_exact_costs_and_rounds_up_the_victory_count():
    """Estimate the solo fallback from the floor of each new training range."""
    source = {level: {"m_ExpNeed": 100 * level} for level in range(1, 6)}

    assert training_budget(pack([[2, 3], [4, 4]]), source, 2) == [8, 7]


@pytest.mark.parametrize("ranges", [([3, 4],), ([2, 2], [4, 4]), ([2, 3], [3, 4]), ([2, 4], [5, 5])])
def test_training_budget_rejects_gaps_overlap_and_extra_ranges(ranges):
    """Make the first camp start at the prior cap and stop at the new cap."""
    source = {level: {"m_ExpNeed": 100 * level} for level in range(1, 6)}

    with pytest.raises(ValueError, match="training"):
        training_budget(pack(ranges), source, 2)
