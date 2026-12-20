"""Check replay counts with synthetic world events."""

import json
from types import SimpleNamespace

import pytest
from replay_ground_moves import replay


def floor():
    """Simulate a one-way edge and a position that cannot survive a restart."""
    return SimpleNamespace(
        class_id=91,
        require_ground_contact=True,
        ground_profile="test",
        accepts_move=lambda a, b: b[0] - a[0] <= 1,
        accepts_saved_position=lambda position, profile: position[2] == 0,
    )


def refusal(point):
    """Build a correction from the origin to a requested endpoint."""
    return json.dumps({"event": "game_position_rejected", "scene": 91, "position": point, "corrected_to": [0, 0, 0]})


def test_one_way_and_unsavable_moves_do_not_count_as_recovered():
    """Count every attempt while distinguishing distinct paths and unrelated events."""
    lines = [
        "server ready",
        '{"event":"game_position_saved","scene":91}',
        '{"event":"game_position_rejected","scene":92}',
        refusal([1, 0, 0]),
        refusal([1, 0, 0]),
        refusal([-2, 0, 0]),
        refusal([3, 0, 0]),
        refusal([0, 0, 1]),
    ]
    assert replay(floor(), lines) == {
        "scene": 91,
        "requests": 5,
        "distinct_moves": 4,
        "forward": 4,
        "bidirectional": 3,
        "recoverable": 2,
    }


@pytest.mark.parametrize("point", [[1, 0], [1, False, 0], [1, float("nan"), 0], None])
def test_bad_event_fails_without_exposing_log_values(point):
    """Reject malformed position data instead of silently improving the rate."""
    with pytest.raises(ValueError, match="line 2$"):
        replay(floor(), [refusal([1, 0, 0]), refusal(point)])


def test_replay_needs_real_samples_and_surface_validation():
    """Avoid reporting a successful check without geometry or matching events."""
    with pytest.raises(ValueError, match="No corrections"):
        replay(floor(), [])
    scene = floor()
    scene.require_ground_contact = False
    with pytest.raises(ValueError, match="ground contact"):
        replay(scene, [refusal([1, 0, 0])])
