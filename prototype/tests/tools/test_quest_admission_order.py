"""Check migration dependencies when new branches move old mission records."""

import pytest
from prepare_quest_level_nine import order_quests


@pytest.mark.parametrize("legacy", [{"legacy_admission": {"prerequisite_id": 45}}, {"legacy_predecessor_id": 45}])
def test_saved_and_new_admissions_both_precede_the_report(legacy):
    """Keep the original receipt reachable after sorting an earlier dependent branch."""
    rows = [
        {"mission_id": 11, "prerequisite_id": 34},
        {"mission_id": 22},
        {"mission_id": 34, "prerequisite_id": 32, **legacy},
        {"mission_id": 32},
        {"mission_id": 45, "prerequisite_id": 42},
        {"mission_id": 42},
    ]
    assert [row["mission_id"] for row in order_quests(rows)] == [32, 42, 45, 34, 11, 22]


def test_hidden_cycle_through_an_old_report_is_rejected():
    """Reject a saved predecessor depending in turn on the migrated report."""
    with pytest.raises(ValueError, match="cycle"):
        order_quests(
            [
                {"mission_id": 11, "legacy_admission": {"prerequisite_id": 12}},
                {"mission_id": 12, "prerequisite_id": 11},
            ]
        )
