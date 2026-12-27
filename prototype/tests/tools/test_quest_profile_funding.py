"""Verify that proposed support receipts use the same compatible character history."""

from quest_profile_funding import funded_history

from pwm.config.mission_access import MissionAccess
from pwm.db.missions import TURNED_IN
from pwm.game.global_missions import MissionProfile


def profile(key, experience):
    """Provide one mounted fixed payout for the route budget."""
    return MissionProfile(11, key, None, None, None, experience, None)


def test_supporting_rewards_raise_the_level_before_the_target_from_one_route():
    """Add independent actual payout steps before a level gate, in a reproducible order."""
    missions = {1: profile(1, 3), 2: profile(2, 1), 3: profile(3, 7), 4: profile(4, 100)}
    gates = {1: MissionAccess(), 2: MissionAccess(min_level=2, all_of=(1,)), 3: MissionAccess(all_of=(1,))}
    gates[4] = MissionAccess(min_level=2)
    result = funded_history(missions, gates, (1, 2), (1, 3, 4), 0, {1: 0, 2: 10})
    assert result == (1, 3, 2)


def test_supporting_rewards_cannot_borrow_a_previous_or_conflicting_payout():
    """Reject the sibling payment and a paid receipt already reflected in the starting balance."""
    missions = {1: profile(1, 0), 2: profile(2, 0), 3: profile(3, 10), 4: profile(4, 10)}
    gates = {1: MissionAccess(), 2: MissionAccess(min_level=2, excluded=(3,)), 3: MissionAccess(), 4: MissionAccess()}
    result = funded_history(missions, gates, (1, 2), (3, 4), 0, {1: 0, 2: 10}, initial_stages={4: TURNED_IN})
    assert result is None


def test_supporting_rewards_do_not_reorder_the_winning_xp_branch():
    """Skip a stale unavailable receipt when it appears before a paid prerequisite."""
    missions = {1: profile(1, 0), 2: profile(2, 0), 3: profile(3, 10), 4: profile(4, 1)}
    gates = {1: MissionAccess(), 2: MissionAccess(min_level=2, all_of=(1,))}
    gates.update({3: MissionAccess(all_of=(4,)), 4: MissionAccess()})
    assert funded_history(missions, gates, (1, 2), (3, 4), 0, {1: 0, 2: 10}) is None
    assert funded_history(missions, gates, (1, 2), (4, 3), 0, {1: 0, 2: 10}) == (1, 4, 3, 2)
