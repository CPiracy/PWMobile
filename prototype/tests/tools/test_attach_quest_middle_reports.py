"""Verify ordinary thresholds preserve the separate acceptance and report maps."""

from attach_quest_middle_reports import OrdinaryReport, build_report


def test_report_can_use_two_confirmed_public_contacts():
    """Keep distinct source and destination contacts with one exact level target."""
    spec = OrdinaryReport.model_validate(
        {
            "mission_id": 7581,
            "predecessor": 7580,
            "level": 65,
            "offer": {"scene_class": 4, "actor_id": 205},
            "recipient": {"scene_class": 91, "actor_id": 900},
        }
    )
    offer = {"data_id": 3464, "position": [1, 2, 3], "radius": 2}
    recipient = {"data_id": 5670, "position": [4, 5, 6], "radius": 2}

    row = build_report(spec, offer, recipient, {"silver": 200, "skill_soul": 80})

    assert row["scene_class"] == 4
    assert row["npc"] == offer
    assert row["turn_in_npc"] == recipient | {"scene_class": 91}
    assert row["prerequisite_id"] == 7580
    assert row["action"] == {"reach_level": 65}
    assert (row["silver"], row["skill_soul"]) == (200, 80)
