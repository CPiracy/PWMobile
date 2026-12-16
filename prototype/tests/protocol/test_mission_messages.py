"""Wire compatibility of mission requests, progress and NPC responses."""

from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from pwm.game import global_missions as missions
from pwm.game.global_game import GameHandler
from pwm.protocol.global_wire import blob, integer


@pytest.mark.parametrize(
    "number",
    [missions.MISSION_ACCEPT, missions.MISSION_COMMIT, missions.MISSION_ABANDON, missions.MISSION_SPECIAL_OPERATE],
)
def test_single_mission_request_rejects_lossy_inputs(number):
    body = integer(1, 916)
    assert missions.requested_mission_id(body, number) == 916
    assert missions.requested_mission_id(integer(1, 2**31 - 1), number) == 2**31 - 1
    for invalid in (
        b"",
        body * 2,
        body + integer(2, 0),
        blob(1, body),
        body[:-1],
        integer(1, 0),
        integer(1, 2**32 + 916),
    ):
        assert missions.requested_mission_id(invalid, number) is None


def test_state_request_requires_explicit_target_zero():
    body = integer(3, 2) + integer(1, 916)
    target = integer(2, 0)
    assert missions.interaction_mission_id(body + target) == 916
    for invalid in (body, body + target * 2, body + integer(2, 2**32), body + target + integer(4, 0)):
        assert missions.interaction_mission_id(invalid) is None


def test_mission_progress_preserves_explicit_zeroes():
    assert missions.mission_parameter(916, 0) == b"\x08\x94\x07\x10\x00\x18\x00\x20\x00"
    assert missions.mission_target_state(916, 2) == b"\x08\x94\x07\x10\x00\x18\x02"


def test_acceptance_preserves_fixed_target_slots_and_failure_omits_entry():
    handler = SimpleNamespace(scene=SimpleNamespace(class_id=11), reply=Mock())
    quest = missions.MissionProfile(11, 916, None, None, None, 0, None)
    GameHandler.publish_mission_acceptance(handler, quest)
    GameHandler.publish_mission_acceptance(handler, None)
    active = blob(3, integer(1, 1) + integer(2, 0) * 5)
    unused = blob(3, integer(1, 0) + integer(2, 0) * 5)
    entry = integer(1, 916) + integer(2, 1) + active + unused * 2
    assert handler.reply.call_args_list == [call(10482, blob(1, entry) + integer(2, 1)), call(10482, integer(2, 0))]
