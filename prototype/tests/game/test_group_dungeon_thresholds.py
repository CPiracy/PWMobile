"""Exercise distinct room receipts and the group's native admission limits."""

from pwm.game.global_missions import MissionArea
from pwm.game.global_phoenix import Readiness


def test_generic_ready_check_has_its_own_floor_and_party_limits():
    """Only whole parties between the activity's actual limits can be admitted."""
    from pwm.game.global_group_dungeons import DungeonRoute

    route = DungeonRoute(2021, 29, 3, 900, MissionArea((170.2, 300.01, 188.19), 2))
    check = Readiness(destination=5, dungeon=route)
    assert not check.accepts((1, 2))
    assert check.accepts((1, 2, 3))
    assert check.accepts((1, 2, 3, 4, 5, 6))
    assert not check.accepts((1, 2, 3, 4, 5, 6, 7))
