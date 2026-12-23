"""Check hypothetical copy geometry without admitting a battle or creating a spawn."""

import pytest
from quest_copy_routes import checked_trip
from test_open_defeats import fixture


@pytest.mark.parametrize(("height", "corrected"), [(2.5, False), (2.0, False), (1.75, True)])
def test_prove_both_legs_on_the_destination_grid(tmp_path, height, corrected):
    """Use only the original XZ coordinates with a supported local floor correction."""
    ground = fixture(tmp_path).ground
    result = checked_trip(400, 50, [1.25, height, 1.25], [5.25, 2.5, 1.25], ground)
    assert result["status"] == "round_trip"
    assert result["entry_adjusted"] is corrected
    assert not result["target_adjusted"]
    assert result["outward_steps"] > 0 and result["return_steps"] > 0


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("height", "ground_unavailable"),
        ("teleport", "outward_unverified"),
        ("partial", "outward_unverified"),
        ("return", "return_unverified"),
    ],
)
def test_one_way_and_invalid_routes_stay_unproved(tmp_path, failure, reason):
    """Reject an invalid intermediate step, a short walk and a one-way route."""
    ground = fixture(tmp_path).ground
    entry, target = [1.25, 2.5, 1.25], [5.25, 2.5, 1.25]

    def planner(scene, start, area):
        """Return a path which fails the requested control."""
        if failure == "teleport":
            return [(3.25, 10.0, 1.25), tuple(target)]
        if failure == "partial" or tuple(start) == tuple(target):
            return []
        return [tuple(target)]

    if failure == "height":
        target[1] += 9
    assert checked_trip(400, 50, entry, target, ground, planner=planner)["status"] == reason
