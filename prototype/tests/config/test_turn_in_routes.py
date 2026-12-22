"""Verify the return leg of mission transfers before starting listeners."""

from struct import pack

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.navigation import PoleGrid


@pytest.fixture
def source():
    """Return a city with a bounded walkable surface."""
    header = pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 1.0, 10.0, 2, 2)
    ground = PoleGrid(header + pack("<IBBHH", 0, 1, 0, 250, 200) * 4)
    point = (0.25, 2.5, 0.25)
    return Scene(6, point, ground=ground, require_ground_contact=True)


@pytest.mark.parametrize(
    ("exit_to", "solo", "error"),
    [
        (6, False, None),
        (None, False, "Interaction destination"),
        (7, False, "Interaction destination"),
        (6, True, "Interaction destination"),
        (8, False, "Scene exit destination"),
    ],
)
def test_turn_in_return_route_matches_server(tmp_path, source, exit_to, solo, error):
    """Check all return destinations including a dedicated challenge on the same map.

    Args:
        tmp_path: Disposable world database directory.
        source: Original city with a bounded ground grid.
        exit_to: Return scene selected for the destination.
        solo: Require independent admission to the destination.
        error: Expected server rejection or None for a valid return.
    """
    point, ground = source.spawn, source.ground
    arrival = Scene(242, point, exit_to=exit_to, heavenfall_start=solo, ground=ground, require_ground_contact=True)
    quest = {
        "mission_id": 17,
        "scene_class": 6,
        "npc": {"data_id": 5, "position": list(point), "radius": 2},
        "action": {"position": list(point), "radius": 0.5, "requires_interaction": True},
        "turn_in_on_interaction": True,
        "enter_scene_on_turn_in": 242,
    }
    options = {"extra_scenes": (arrival, Scene(7, point)), "quest": quest}
    with LocalWorldServer(tmp_path / "mission.db", port=0, allow_registration=True) as web:
        if error:
            with pytest.raises(ValueError, match=error):
                GlobalGameServer(web, 0, source, send_mask=b"fixture", **options)
        else:
            with GlobalGameServer(web, 0, source, send_mask=b"fixture", **options):
                pass
    gaps = acceptance_gaps(source, options)
    routes = [gap for gap in gaps if gap.startswith(("Mission 17:", "Scene 242: missing exit"))]
    if error is None:
        assert not routes
    elif exit_to == 8:
        assert "Scene 242: missing exit destination 8" in routes
    else:
        assert "Mission 17: interaction destination 242 must return to scene 6 without solo admission" in routes


def test_preflight_validates_return_coordinates_on_the_destination(source):
    """Reject an exit outside the supported area even with both maps registered.

    Args:
        source: Original city with a bounded ground grid.
    """
    arrival = Scene(242, source.spawn, exit_to=6, exit_position=(2.25, 2.5, 0.25))
    with pytest.raises(ValueError, match="Scene exit position"):
        acceptance_gaps(source, {"extra_scenes": (arrival,)})
