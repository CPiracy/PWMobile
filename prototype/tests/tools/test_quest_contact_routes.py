"""Exercise authored public approaches with disk and in-memory coordinates."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import attach_guild_commissions
import pytest

from pwm.game.global_missions import MissionArea


@pytest.mark.parametrize("as_point", [list, tuple])
def test_checked_route_uses_each_distinct_anchor_in_both_directions(monkeypatch, as_point):
    """Retry at the fallback after an inaccessible spawn and verify the walk back."""
    spawn = (2.0, 0.0, 1.0)
    safe = (9.0, 0.0, 1.0)
    goal = (3.0, 0.0, 1.0)
    scene = SimpleNamespace(class_id=6, spawn=as_point(spawn), recovery_point=as_point(safe))
    walk = Mock(side_effect=[AssertionError("wall"), [goal], [safe]])
    monkeypatch.setattr(attach_guild_commissions, "route_to", walk)
    attach_guild_commissions.check_approach(scene, goal, 1)
    constraints = {"dry_only": True, "max_positions": 30_000}
    assert walk.call_args_list == [
        call(scene, spawn, MissionArea(goal, 1), **constraints),
        call(scene, safe, MissionArea(goal, 1), **constraints),
        call(scene, goal, MissionArea(safe, 1), **constraints),
    ]
