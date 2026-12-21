"""Check replay counts with synthetic world events."""

import json
import struct
from types import SimpleNamespace

import pytest
from replay_ground_moves import check_safe_point, replay


def floor():
    """Simulate a one-way edge and a position that cannot survive a restart."""
    return SimpleNamespace(
        class_id=91,
        require_ground_contact=True,
        ground_profile="test",
        wall_slide=lambda a, b: None,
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
        "repeated_correction_runs": 1,
        "longest_correction_run": 5,
        "forward": 4,
        "slide_candidates": 0,
        "recorded_slides": 0,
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


@pytest.mark.parametrize("event", ["game_position_saved", "game_scene_assigned", "game_wall_slide"])
def test_correction_runs_are_scoped_to_one_role_and_reset_on_progress(event):
    """Distinguish repeated wall contact from isolated corrections in a shared log."""
    rejected = dict(json.loads(refusal([1, 0, 0])), role_id=1, instance=1)
    events = [
        rejected,
        dict(rejected, role_id=2),
        dict(rejected, position=[2, 0, 0]),
        dict(rejected, event=event),
        rejected,
        dict(rejected, instance=2),
        dict(rejected, corrected_to=[1, 0, 0]),
        dict(rejected, corrected_to=[1, 0, 0]),
    ]
    report = replay(floor(), map(json.dumps, events))
    assert report["repeated_correction_runs"] == 2
    assert report["longest_correction_run"] == 2


def test_recorded_slides_do_not_count_as_rejections():
    """Report a slide-only log without mixing scenes or inventing a refusal."""
    lines = [json.dumps({"event": "game_wall_slide", "scene": scene}) for scene in (91, 92, 91)]
    report = replay(floor(), lines)
    assert report["recorded_slides"] == 2
    assert report["requests"] == report["slide_candidates"] == report["longest_correction_run"] == 0


def test_replayed_slide_candidates_are_distinct_from_direct_moves():
    """Count eligible projections by frequency without crediting the requested endpoint."""
    scene = floor()
    scene.wall_slide = lambda a, b: (a[0], a[1], b[2]) if b[2] else None
    blocked = refusal([2, 0, 1])
    report = replay(scene, [blocked, blocked, refusal([1, 0, 1]), refusal([2, 0, 0])])
    assert report["slide_candidates"] == 2
    assert report["forward"] == 1
    assert report["recorded_slides"] == 0


def test_invalid_role_does_not_merge_unrelated_runs():
    """Reject malformed role identifiers without including their contents."""
    with pytest.raises(ValueError, match="line 1$"):
        replay(floor(), ['{"event":"game_position_saved","role_id":[]}'])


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


@pytest.mark.parametrize(
    ("top", "hint", "expected"),
    [((), 4.5, None), ((243,), 4.5, 2.43), ((243, 417), 4.5, None), ((243, 417), 2.43, 2.43)],
)
def test_safe_point_requires_one_unambiguous_surface(tmp_path, top, hint, expected):
    """Project stale heights only when the cell has one unconditional floor.

    Args:
        tmp_path: Temporary root for the small scene table.
        top: Floor heights in centimetres.
        hint: Authored recovery height in world units.
        expected: Selected height or None if no floor is unambiguous.
    """
    from pwm.game.global_game import Scene
    from pwm.game.navigation import PoleGrid

    path = tmp_path / "UpdateResPackage/ResData/EN/Table/SceneClass_JD.txt"
    path.parent.mkdir(parents=True)
    path.write_text(f"Id\tSafe_x\tSafe_y\tSafe_z\n91\t0.25\t{hint}\t0.25\n", encoding="utf-8")
    grid = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 18.0, 2, 1)
    target = struct.pack("<IBB", 0, len(top), 0) + b"".join(struct.pack("<HH", y, y - 10) for y in top)
    ground = PoleGrid(grid + target + struct.pack("<IBBHH", 0, 1, 0, 243, 181))
    scene = Scene(91, (0.75, 2.43, 0.25), ground=ground, require_ground_contact=True)
    if expected is None:
        with pytest.raises(ValueError):
            check_safe_point(scene, tmp_path)
        assert scene.spawn == (0.75, 2.43, 0.25)
        return
    report = check_safe_point(scene, tmp_path)
    assert report["source"] == (0.25, hint, 0.25)
    assert report["position"] == (0.25, expected, 0.25)
    assert report["restorable"] and report["valid_return"]
    assert report["round_trip_steps"] == ["+x"]
    assert scene.spawn == (0.75, 2.43, 0.25)
    if hint == expected:
        assert ground.resolve_entry(report["source"]) == report["position"]
    else:
        with pytest.raises(ValueError):
            ground.resolve_entry(report["source"])


@pytest.mark.parametrize(
    ("height", "expected"),
    [(2.43, 2.43), (4.17, 4.17), (4.5, None), (float("nan"), None)],
)
def test_safe_height_requires_exact_match_when_floors_overlap(height, expected):
    """Distinguish a known level from an ambiguous height near an upper floor."""
    from pwm.game.navigation import PoleGrid

    grid = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 18.0, 1, 1)
    ground = PoleGrid(grid + struct.pack("<IBBHHHH", 0, 2, 0, 243, 181, 417, 380))
    if expected is None:
        with pytest.raises(ValueError):
            ground.resolve_entry((0.25, height, 0.25), recovery=True)
    else:
        assert ground.resolve_entry((0.25, height, 0.25), recovery=True) == (0.25, expected, 0.25)
