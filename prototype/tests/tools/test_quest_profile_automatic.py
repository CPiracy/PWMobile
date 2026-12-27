"""Audit automatic enrollment that precedes a personal area's objective."""

import pytest
from quest_profile_routes import auto_follow_up

from pwm.db.missions import TURNED_IN
from pwm.game.global_missions import AreaPrerequisite, AreaTarget, MissionProfile


@pytest.mark.parametrize(
    "parent,child,town,room,location,seconds",
    [
        (4227, 4228, 213, 455, [21.91, 81.03, 126.72], 2),
        (4339, 4340, 11, 479, [64.06, 37.65, 23.0], 3),
    ],
)
def test_automatic_entry_precedes_its_own_area_receipt(parent, child, town, room, location, seconds):
    """Match the native hand-ins that reserve a private objective before its client receipt."""
    source = MissionProfile(town, parent, None, None, None, 0, None, auto_accept_next=child)
    area = AreaTarget(position=location, radius=0.55, seconds=seconds)
    staged = MissionProfile(
        town,
        child,
        None,
        None,
        None,
        0,
        parent,
        arrival_scene=room,
        area_in_arrival=True,
        area_prerequisite=AreaPrerequisite(child, room, (area,)),
    )
    missions = {parent: source, child: staged}
    assert staged.area_after_entry
    assert auto_follow_up(missions, {parent: TURNED_IN}, source, 0, 300) is staged
    assert auto_follow_up(missions, {parent: TURNED_IN}, source, 0, 300, selected=child) is None
