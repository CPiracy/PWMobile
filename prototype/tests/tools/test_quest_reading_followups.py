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

    updated, expected = dialogues.link_automatic_followups(installed, before, additions, {60: 62}, kind="reading")
    assert updated == [installed[0] | {"auto_accept_next": 62}, installed[1]]
    assert "auto_accept_next" not in installed[0]
    assert expected | additions == parse_missions([*updated, reader])
    assert expected[60].silver == before[60].silver
    assert expected[61] == before[61]

    with pytest.raises(ValueError, match="empty reading follow-up"):
        dialogues.link_automatic_followups(updated, expected, additions, {60: 62}, kind="reading")
    with pytest.raises(ValueError, match="empty reading follow-up"):
        dialogues.link_automatic_followups(installed, before, additions, {61: 62}, kind="reading")


def test_visit_link_preserves_report_and_requires_checked_delayed_entry():
    """An accepted private visit opens after the original public report."""
    contact = {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8}
    installed = [{"mission_id": 2315, "scene_class": 11, "npc": contact, "action": {"speak": True}, "silver": 5}]
    before = parse_missions(installed)
    visit = {
        "mission_id": 2316,
        "scene_class": 11,
        "npc": None,
        "turn_in_npc": contact,
        "prerequisite_id": 2315,
        "action": {
            "copy_scene": {
                "scene_class": 83,
                "min_level": 1,
                "professions": [4],
                "excluded_missions": [],
                "enter_on_accept": False,
                "entry_area": {"position": contact["position"], "radius": 0.8},
                "return_position": contact["position"],
                "events": [{"interaction": {"position": [127.75, 305.03, 92.75], "radius": 0.8}}],
            }
        },
    }
    additions = {2316: parse_mission(visit, None)}
    updated, expected = dialogues.link_automatic_followups(installed, before, additions, {2315: 2316}, kind="visit")
    assert updated == [installed[0] | {"auto_accept_next": 2316}]
    assert expected | additions == parse_missions([*updated, visit])
    with pytest.raises(ValueError, match="empty reading follow-up"):
        dialogues.link_automatic_followups(installed, before, additions, {2315: 2316}, kind="reading")
