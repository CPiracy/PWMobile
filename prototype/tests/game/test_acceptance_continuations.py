"""Exercise the acceptance scheduler for ordinary authored mission branches."""

from dataclasses import replace

import acceptance_starts
import pytest

from pwm.config.mission_access import MissionAccess
from pwm.game.global_missions import MissionArea, MissionNpc, MissionProfile


def profile(mission_id, *, npc=True, **options):
    """Build a mission with an ordinary NPC and optional authored prerequisites.

    Args:
        mission_id: Mission identifier.
        npc: Whether the mission has a manual giver.
        options: Other authored fields for this mission.

    Returns:
        An ordinary mission profile for scheduler tests.
    """
    contact = MissionNpc(1, 41, MissionArea((0.0, 0.0, 0.0), 1.0))
    return MissionProfile(41, mission_id, contact if npc else None, contact, None, 1, 10, **options)


def test_independent_offers_use_an_eligible_model_only():
    """Create an independent role from valid profession and model pairs."""
    roles = {(0, 0), (2, 1), (3, 0)}
    assert acceptance_starts.independent_model(profile(10), roles) == (0, 0)
    mission = profile(10, access=MissionAccess(professions=(1, 2)))
    assert acceptance_starts.independent_model(mission, roles) == (2, 1)
    with pytest.raises(ValueError, match="10"):
        acceptance_starts.independent_model(mission, {(0, 0)})


def test_multiple_manual_children_precede_the_automatic_child():
    """Preserve each ordinary side route while an automatic child awaits delivery."""
    first = profile(11, speak=True)
    automatic = profile(12, npc=False, complete_on_accept=True)
    second = profile(13, pay_silver=3)
    allowed, denied = acceptance_starts.continuation_choices((automatic, second, first), profession=0, automatic=12)
    assert [mission.mission_id for mission in allowed] == [11, 13, 12]
    assert denied == []


def test_access_restricts_the_scheduler_even_without_a_profession_transfer():
    """Exercise foreign gated branches as refusals for each role."""
    branch = profile(19, access=MissionAccess(professions=(0, 2)))
    assert acceptance_starts.continuation_choices([branch], 0, None) == ([branch], [])
    assert acceptance_starts.continuation_choices([branch], 1, None) == ([], [branch])


def test_queue_visits_all_children_and_descendants_once():
    """Keep earlier and deferred siblings when a manual route itself branches."""
    starter = profile(10, auto_accept_next=12)
    first = profile(11)
    automatic = profile(12, npc=False, complete_on_accept=True)
    second = profile(13, pay_silver=3)
    descendant = profile(14)
    missions = {item.mission_id: item for item in (starter, first, automatic, second, descendant)}
    by_parent = {10: [automatic, second, first], 11: [descendant], 14: [second]}
    pending, considered = [], set()
    parent = 10
    visited = []
    while True:
        state = ("local", 1, 41, (0.0, 0.0, 0.0), parent, "0:0")
        chosen, denied = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
        assert denied == []
        if chosen is None:
            break
        parent = chosen.mission_id
        visited.append(parent)
    assert visited == [11, 14, 13, 12]


def test_queue_preserves_earlier_completed_parents():
    """Discover a manual sibling of an earlier starter or guide delivery."""
    starter = profile(10)
    latest = profile(11)
    first = profile(12)
    second = profile(13)
    missions = {item.mission_id: item for item in (starter, latest, first, second)}
    state = ("local", 1, 41, (0.0, 0.0, 0.0), 11, "0:0")
    pending, considered = [], set()
    chosen, denied = acceptance_starts.next_continuation(
        state, {10: [first], 11: [second]}, missions, pending, considered, completed_parents=(10,)
    )
    assert (chosen.mission_id, [item.mission_id for item in pending], denied) == (13, [12], [])


@pytest.mark.parametrize(("profession", "own", "foreign"), [(0, 15, 16), (2, 16, 15)])
def test_transfer_branches_wait_for_local_tasks_and_reject_other_professions(profession, own, foreign):
    """Select the role's own transfer only after other local objectives.

    Args:
        profession: Character following the private report branch.
        own: Transfer available for this profession.
        foreign: Transfer belonging to another profession.
    """
    report = profile(10, arrival_report=True)
    local = profile(11)
    first_transfer = replace(profile(15, transfer_profession=0, speak=True), scene_class=42)
    second_transfer = replace(profile(16, transfer_profession=2, speak=True), scene_class=43)
    missions = {item.mission_id: item for item in (report, local, first_transfer, second_transfer)}
    by_parent = {10: [second_transfer, first_transfer, local]}
    state = ("local", 1, 41, (0.0, 0.0, 0.0), 10, f"{profession}:0")
    pending, considered = [], set()
    chosen, denied = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert (chosen.mission_id, [item.mission_id for item in denied]) == (11, [foreign])
    assert [item.mission_id for item in pending] == [own]
    state = (*state[:4], 11, state[5])
    chosen, denied = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert (chosen.mission_id, denied, pending) == (own, [], [])


def test_queue_finishes_local_automatic_mission_before_arrival_scene():
    """Deliver the deferred city mission before leaving through a manual descendant."""
    starter = profile(10, auto_accept_next=12)
    side = profile(11)
    automatic = profile(12, npc=False, complete_on_accept=True)
    arrival = profile(13, arrival_scene=146)
    missions = {item.mission_id: item for item in (starter, side, automatic, arrival)}
    by_parent = {10: [automatic, side], 11: [arrival]}
    pending, considered = [], set()
    state = ("local", 1, 41, (0.0, 0.0, 0.0), 10, "0:0")
    chosen, _ = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert chosen.mission_id == 11
    state = (*state[:4], 11, state[5])
    chosen, _ = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert chosen.mission_id == 12
    state = (*state[:4], 12, state[5])
    chosen, _ = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert (chosen.mission_id, pending) == (13, [])


def test_returning_journey_precedes_one_way_public_delivery():
    """Defer a permanent departure until the private journey returns to the city."""
    first = profile(10)
    public = replace(profile(11, public_transfer=True, speak=True), scene_class=45)
    journey = profile(12, arrival_scene=146)
    missions = {item.mission_id: item for item in (first, public, journey)}
    by_parent = {10: [public, journey]}
    pending, considered = [], set()
    state = ("local", 1, 41, (0.0, 0.0, 0.0), 10, "0:0")
    selected, _ = acceptance_starts.next_continuation(state, by_parent, missions, pending, considered)
    assert (selected, pending) == (journey, [public])


def test_last_private_step_can_return_to_a_deferred_public_delivery():
    """Stay for private tasks and use the registered exit before resuming the public branch."""
    public = replace(profile(11, public_transfer=True, speak=True), scene_class=45)
    private = replace(profile(12, npc=False), scene_class=146, turn_in_npc=None)
    resume = acceptance_starts.exit_for_pending_branch
    assert resume(146, 41, [public], [])
    assert not resume(146, 41, [public], [private])
    assert not resume(146, 41, [public, private], [])
    assert not resume(146, 42, [public], [])
    assert not resume(146, 41, [], [])
