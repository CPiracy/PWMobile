"""Exercise ordered trail sessions against the owning connection's clock."""

import pytest

from pwm.game.trail_trials import TrailPhase, parse_trail

START = (0.25, 2.5, 0.25)
MID = (1.25, 2.5, 0.25)
END = (2.25, 2.5, 0.25)


def policy(mode="follow", **changes):
    """Build two small, separate phases over a flat practice floor."""
    return {
        "mode": mode,
        "positions": [list(START), list(MID), list(END)],
        "radius": 0.2,
        "seconds": 2.0,
        "leash": 0.75,
        "actor_data_id": 7501,
    } | changes


def test_follower_must_start_near_the_actor_and_wait_for_each_leg():
    """Reject shortcuts to the finish, premature approaches and out-of-order movement."""
    trail = parse_trail(policy())
    assert trail.advance(0, None, MID, END, 0) == (None, False)
    first, credit = trail.advance(0, None, START, (0.5, 2.5, 0.25), 0)
    assert first == TrailPhase(0, 0) and not credit
    assert trail.actor_position(first, 1) == (0.75, 2.5, 0.25)
    assert trail.advance(0, first, (0.5, 2.5, 0.25), MID, 1) == (first, False)
    assert trail.advance(0, first, (0.5, 2.5, 0.25), MID, 2)[1]
    assert trail.advance(1, first, START, END, 3) == (None, False)
    assert trail.advance(0, first, (0.5, 2.5, 0.25), END, 2) == (None, False)


def test_hazards_cover_the_entire_verified_movement_segment():
    """Require a detour around the guard instead of checking only the final position."""
    trail = parse_trail(
        policy("stealth", actor_data_id=None, hazards=[{"position": [0.75, 2.5, 0.25], "radius": 0.15}])
    )
    assert trail.advance(0, None, START, MID, 2) == (None, False)
    side = (0.25, 2.5, 0.75)
    first, credit = trail.advance(0, None, START, side, 0)
    assert first == TrailPhase(0, 0) and not credit
    assert trail.advance(0, first, side, MID, 2)[1]
    assert trail.advance(0, first, side, MID, 31) == (None, False)


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "unknown"},
        {"positions": [list(START), list(START)]},
        {"positions": [list(START), list(MID)]},
        {"seconds": 0},
        {"leash": 0.1},
        {"actor_data_id": None},
        {"hazards": [{"position": list(MID), "radius": 0.2}]},
    ],
)
def test_trail_rejects_ambiguous_or_unverifiable_routes(change):
    """Reject modes, radii, actors and hazards that make a route undefined."""
    with pytest.raises(ValueError):
        parse_trail(policy(**change))
