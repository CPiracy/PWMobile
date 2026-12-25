"""Verify additions may open a reading without rewriting an installed reward."""

import attach_quest_dialogues as dialogues
import pytest
from pwm.game.global_missions import parse_mission, parse_missions


def test_reading_link_changes_only_the_declared_parent_field():
    """Apply one explicit empty follow-up and preserve every other rule and reward."""
    contact = {"data_id": 1, "position": [0, 0, 0], "radius": 0.8}
    installed = [
        {"mission_id": key, "scene_class": 11, "npc": contact, "action": {"speak": True}, "silver": key}
        for key in (60, 61)
    ]
    before = parse_missions(installed)
    reader = {
        "mission_id": 62,
        "scene_class": 11,
        "npc": None,
        "action": {"read_message": True},
        "prerequisite_id": 60,
        "can_abandon": False,
        "experience": 2,
        "silver": 3,
    }
    additions = {62: parse_mission(reader, None)}

    updated, expected = dialogues.link_reading_followups(installed, before, additions, {60: 62})
    assert updated == [installed[0] | {"auto_accept_next": 62}, installed[1]]
    assert "auto_accept_next" not in installed[0]
    assert expected | additions == parse_missions([*updated, reader])
    assert expected[60].silver == before[60].silver
    assert expected[61] == before[61]

    with pytest.raises(ValueError, match="empty reading follow-up"):
        dialogues.link_reading_followups(updated, expected, additions, {60: 62})
    with pytest.raises(ValueError, match="empty reading follow-up"):
        dialogues.link_reading_followups(installed, before, additions, {61: 62})
