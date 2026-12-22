"""Check mission coverage across independent acceptance scenarios."""

import pytest
from acceptance_turn_ins import turn_in_counts


def test_coverage_counts_only_successful_events_across_runs(tmp_path):
    """Keep distinct scenarios independent even when their role IDs overlap."""
    first = tmp_path / "first.log"
    other = tmp_path / "other.log"
    first.write_text(
        '...{"event": "game_mission_turned_in", "mission_id": 91, "role_id": 1}\n'
        '{"event": "game_mission_accepted", "mission_id": 92}\n'
        "4 passed in 1.5s\n",
        encoding="utf-8",
    )
    other.write_text(
        '{"event":"game_mission_turned_in","mission_id":91,"role_id":1}\n'
        '{"event":"game_mission_turned_in","mission_id":93,"role_id":1}\n',
        encoding="utf-8",
    )
    assert turn_in_counts([first, other]) == {91: 2, 93: 1}
    with pytest.raises(ValueError, match="Duplicate acceptance log"):
        turn_in_counts([first, first])


@pytest.mark.parametrize("value", ["false", "null", "-1", "0", "1.5", '"91"', ""])
def test_invalid_turn_in_cannot_count_as_evidence(tmp_path, value):
    """Reject malformed mission IDs without printing the original event."""
    source = tmp_path / "partial.log"
    source.write_text('{"event":"game_mission_turned_in","mission_id":' + value + "}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"partial.log:1"):
        turn_in_counts([source])
