"""Exercise the five restored story handoffs on the composed world."""

import os
from functools import partial

import pytest
from acceptance_exorcism import inventory
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile
from test_trail_cases_tcp import play_mounted_trail
from test_void_trials_tcp import play_ayan_encounter

from pwm.db import missions


@pytest.fixture(scope="module")
def handoff_world():
    """Mount the selected profile once and reuse checked terrain routes."""
    selected = os.environ.get("PWM_NATIVE_HANDOFF_PROFILE")
    if selected is None:
        pytest.skip("composed native handoff profile was not selected")
    with pytest.MonkeyPatch.context() as settings, cache_route_searches():
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        yield load_profile()


def finish_delivery(career):
    """Deliver the note issued by 4823 at the ordinary recipient."""
    quest = career.game.missions[4823]
    operation = quest.item_operation
    assert (operation.kind, operation.item_id, operation.count, operation.issue_at_accept) == ("deliver", 1153, 1, True)
    assert career.stage(4545) is None
    opening = inventory(career)[operation.item_id]
    career.walk(quest.npc.area)
    career.accept(quest.mission_id)
    career.accept(quest.mission_id, False)
    career.commit(quest.mission_id, False)
    assert inventory(career)[operation.item_id] == opening + operation.count
    career.walk(quest.turn_in_npc.area)
    career.commit(quest.mission_id)
    career.commit(quest.mission_id, False)
    assert career.stage(quest.mission_id) == missions.TURNED_IN
    assert inventory(career)[operation.item_id] == opening


def accept_successor(career, *, paid, successor, legacy_gate):
    """Admit an ordinary continuation after the role earns the native prerequisite."""
    assert career.stage(paid) == missions.TURNED_IN
    assert career.stage(legacy_gate) is None
    assert career.stage(successor) is None
    quest = career.game.missions[successor]
    travel(career, quest.npc.scene_class)
    career.walk(quest.npc.area)
    career.accept(successor)
    assert career.stage(successor) == missions.ACCEPTED
    if successor == 4822:
        career.finish(successor)
        finish_delivery(career)


@pytest.mark.parametrize(
    ("root", "paid", "successor", "legacy_gate"),
    (
        (3313, 3315, 3316, 3258),
        (4983, 4983, 4984, 4469),
        (4834, 4821, 4822, 4823),
        (2393, 2393, 2394, 2384),
        (3399, 3399, 3400, 3395),
    ),
)
def test_mounted_report_opens_ordinary_successor(tmp_path, handoff_world, root, paid, successor, legacy_gate):
    """Finish the actual objective and take its next quest at the original contact."""
    follow = partial(accept_successor, paid=paid, successor=successor, legacy_gate=legacy_gate)
    if root == 4983:
        play_ayan_encounter(tmp_path, handoff_world, on_public_return=follow)
    else:
        play_mounted_trail(tmp_path, handoff_world, root, "stationary", on_public_return=follow)
