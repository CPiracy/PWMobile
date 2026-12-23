"""Ensure the next quest starts where the previous one was actually reported."""

from types import SimpleNamespace

import pytest

from pwm.config.mission_rules import handoff_scene


@pytest.mark.parametrize(
    "previous,expected",
    [
        ({"scene_class": 13}, 13),
        ({"scene_class": 13, "action": {"arrival_scene": 52}}, 52),
        ({"scene_class": 52, "arrival_report": True, "turn_in_npc": {"scene_class": 13}}, 13),
        ({"scene_class": 52, "arrival_report": True, "turn_in_npc": {"scene_class": 52}}, 52),
        ({"scene_class": 52, "turn_in_npc": {"scene_class": 13}}, 52),
    ],
)
def test_handoff_after_remote_report(previous, expected):
    """Continue at the checked public exit only after a remote report.

    Args:
        previous: Predecessor definition before runtime parsing.
        expected: Map where a follow-up is allowed.
    """
    scenes = {52: SimpleNamespace(arrival_only=True, exit_to=13), 13: SimpleNamespace(supports_public_return=True)}
    assert handoff_scene(previous, scenes) == expected


@pytest.mark.parametrize("exit_to,public", [(14, True), (13, False)])
def test_wrong_report_map_cannot_bridge_cities(exit_to, public):
    """Refuse an unrelated city or another private instance.

    Args:
        exit_to: Configured private scene exit.
        public: Whether the actual report map allows public roles.
    """
    previous = {"scene_class": 52, "arrival_report": True, "turn_in_npc": {"scene_class": 13}}
    scenes = {
        52: SimpleNamespace(arrival_only=True, exit_to=exit_to),
        13: SimpleNamespace(supports_public_return=public),
    }
    with pytest.raises(ValueError, match="public report"):
        handoff_scene(previous, scenes)
