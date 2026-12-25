"""Validate the authored routes used by persistent AirBus travel."""

from copy import deepcopy

import pytest

from pwm.config.practice import AirBus
from pwm.game.global_airbus import parse_airbus
from pwm.game.global_game import Scene


@pytest.fixture
def route():
    """Return a three-map route with a landing separate from the flight position."""
    return {
        "line_id": 4,
        "scene_class": 41,
        "position": [1, 0, 0],
        "radius": 2,
        "create_mission": 701,
        "remove_mission": 702,
        "unlock_missions": [701],
        "arrival": {"position": [30, 0, 5], "radius": 1, "last_index": 8, "min_travel_ms": 3000},
        "transfers": [
            {
                "scene_class": 42,
                "position": [10, 0, 3],
                "checkpoint_position": [6, 12, 4],
                "resume_position": [10, 12, 3],
                "radius": 1,
                "next_index": 3,
                "min_travel_ms": 1000,
            },
            {
                "scene_class": 43,
                "position": [20, 0, 5],
                "checkpoint_position": [15, 11, 5],
                "radius": 1,
                "next_index": 6,
                "min_travel_ms": 2000,
            },
        ],
    }


def test_airbus_route_keeps_checkpoints_in_declared_order(route):
    """Load the structured profile and retain both saved and flight coordinates."""
    assert len(AirBus.model_validate(route).transfers) == 2
    scenes = {key: Scene(key, (0, 0, 0)) for key in (41, 42, 43)}
    (point,) = parse_airbus([route], scenes, {701: None})[(41, 4)]
    first, second = point.transfers
    assert (first.scene_class, first.next_index, second.scene_class, second.next_index) == (42, 3, 43, 6)
    assert first.destination.position == (10, 0, 3)
    assert first.resume.position == (10, 12, 3)
    assert second.resume == second.destination
    assert point.resume_key == parse_airbus([deepcopy(route)], scenes, {701: None})[(41, 4)][0].resume_key


@pytest.mark.parametrize("problem", ("two_formats", "empty", "bad_order", "bad_time", "private", "no_finish"))
def test_airbus_route_refuses_incoherent_segments(route, problem):
    """Reject configurations whose order, destination or completion cannot be checked."""
    scenes = {key: Scene(key, (0, 0, 0)) for key in (41, 42, 43)}
    if problem == "two_formats":
        route["transfer"] = route["transfers"][0]
    elif problem == "empty":
        route["transfers"] = []
    elif problem == "bad_order":
        route["transfers"][1]["next_index"] = 3
    elif problem == "bad_time":
        route["transfers"][1]["min_travel_ms"] = 500
    elif problem == "private":
        scenes[43] = Scene(43, (0, 0, 0), exit_to=42)
    else:
        del route["arrival"]
    with pytest.raises(ValueError, match="AirBus"):
        parse_airbus([route], scenes, {701: None})
