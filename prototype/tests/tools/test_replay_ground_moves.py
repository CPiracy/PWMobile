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
        ground_correction=lambda p: tuple(round(x * 100) for x in p),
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
        "invalid_nearest_returns": 0,
        "invalid_ground_returns": 0,
        "recorded_returns": 0,
        "invalid_recorded_returns": 0,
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


def test_invalid_rounded_corrections_are_separate_from_refused_moves():
    """Count returns across a cliff independently of steps into the obstruction."""
    import struct

    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    low = struct.pack("<IBBHH", 0, 1, 0, 110, 50)
    high = struct.pack("<IBBHH", 0, 1, 0, 630, 600)
    grid = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 8.0, 2, 1) + low + high)
    scene = Scene(91, (0.25, 1.1, 0.25), ground=grid, require_ground_contact=True)
    event = json.loads(refusal([0.75, 6.3, 0.25]))
    lines = [json.dumps(dict(event, corrected_to=[x, 1.1, 0.25])) for x in (0.499, 0.499, 0.25)]
    report = replay(scene, lines)
    assert report["requests"] == 3
    assert report["forward"] == 0
    assert report["invalid_nearest_returns"] == 2
    assert report["invalid_ground_returns"] == 0


def test_replay_measures_recorded_corrections_independently_of_simulations():
    """Do not infer the old server reply from the current correction algorithm."""
    old = refusal([3, 0, 0])
    entry = json.loads(old)
    valid = json.dumps(dict(entry, correction_cm=[0, 0, 0]))
    invalid = json.dumps(dict(entry, correction_cm=[0, 0, 1]))
    report = replay(floor(), [old, valid, invalid, invalid])
    assert report["requests"] == 4 and report["distinct_moves"] == 1
    assert report["recorded_returns"] == 3 and report["invalid_recorded_returns"] == 2
    assert report["invalid_ground_returns"] == 0


@pytest.mark.parametrize("value", [[0, 0], [1.1, 0, 1], [True, 1, 2], "abc", [0, 0, 2**31]])
def test_replay_rejects_invalid_recorded_coordinates(value):
    """Report malformed centimetre values rather than rounding them again."""
    line = json.dumps(dict(json.loads(refusal([3, 0, 0])), correction_cm=value))
    with pytest.raises(ValueError, match="line 1"):
        replay(floor(), [line])
