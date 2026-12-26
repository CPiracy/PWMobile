"""Verify an authored manual chapter followed by contact-free level reports."""

from attach_quest_dialogues import toml_values
from attach_quest_veteran_reports import LevelSeries, build_series

from pwm.config.quests import Quest


def test_each_report_preserves_its_floor_and_the_automatic_tail_has_one_parent():
    """Keep the contact for manual steps and queue each later native report once."""
    plan = LevelSeries.model_validate(
        {
            "parent": 2351,
            "scene_class": 11,
            "contact": {"server_id": 2005657, "data_id": 5657, "position": [1, 2, 3]},
            "radius": 0.8,
            "steps": [
                {"mission_id": 1947, "level": 80},
                {"mission_id": 242, "level": 106},
                {"mission_id": 1872, "level": 107, "automatic": True},
                {"mission_id": 1873, "level": 109, "automatic": True},
            ],
        }
    )
    npc = {"data_id": 5657, "position": [1, 2, 3], "radius": 0.8}
    first, manual, automatic, last = build_series(
        plan,
        npc,
        {1947: 75, 242: 1, 1872: 103, 1873: 106},
        {1947: {"silver": 1000}, 242: {}, 1872: {"items": [{"item_id": 846, "quantity": 1}]}, 1873: {}},
    )

    assert first["access"] == {"min_level": 75}
    assert first["prerequisite_id"] == 2351
    assert manual["npc"] == npc
    assert manual["auto_accept_next"] == 1872
    assert automatic["personal_level_report"] is True
    assert Quest.model_validate(toml_values(automatic)).personal_level_report is True
    assert automatic["npc"] is None
    assert automatic["prerequisite_id"] == 242
    assert automatic["action"] == {"reach_level": 107}
    assert automatic["items"] == [{"item_id": 846, "quantity": 1}]
    assert automatic["auto_accept_next"] == 1873
    assert last["prerequisite_id"] == 1872
    assert "auto_accept_next" not in last
