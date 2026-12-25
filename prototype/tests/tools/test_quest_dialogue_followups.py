"""Verify reports retain mounted and alternative prerequisites."""

from types import SimpleNamespace

import attach_quest_dialogues as dialogues
import pytest

from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions


def test_followup_dialogues_preserve_alternatives_and_continue_in_order(monkeypatch):
    """Keep distinct physical contacts and allow either installed predecessor."""
    guide = SceneNpc(20001, 1, (0, 0, 0), 1, 1)
    clerk = SceneNpc(20002, 2, (3, 0, 0), 1, 1)
    scene = SimpleNamespace(
        class_id=11, npcs=(guide, clerk), spawn=guide.position, require_ground_contact=True, supports_public_return=True
    )
    guide_contact = {"data_id": guide.data_id, "position": list(guide.position), "radius": 0.8}
    old = [{"mission_id": key, "scene_class": 11, "npc": guide_contact, "action": {"speak": True}} for key in (60, 61)]
    policy = {
        "contact_radius": 0.8,
        "reports": [
            {
                "mission_id": 62,
                "scene_class": 11,
                "giver": guide.server_id,
                "recipient": clerk.server_id,
                "prerequisites": [60, 61],
                "experience": 1,
                "silver": 2,
            },
            {
                "mission_id": 63,
                "scene_class": 11,
                "giver": clerk.server_id,
                "recipient": guide.server_id,
                "prerequisites": [62],
                "experience": 2,
                "silver": 3,
            },
        ],
    }

    def walk(_scene, start, area, **kwargs):
        """Return synthetic grounded endpoints for the authored rule test."""
        assert isinstance(area, MissionArea)
        assert kwargs["dry_only"]
        return [] if area.position == start else [area.position]

    monkeypatch.setattr(dialogues, "route_to", walk)
    previous = parse_missions(old)
    rows = dialogues.build_dialogue_followups(policy, {11: scene}, previous)
    quests = parse_missions([*old, *rows])

    assert {key: quests[key] for key in previous} == previous
    assert quests[62].prerequisites == (60, 61)
    assert quests[63].prerequisites == (62,)
    assert quests[62].turn_in_npc == quests[63].npc
    assert (quests[63].experience, quests[63].silver) == (2, 3)

    policy["reports"][0]["prerequisites"] = [64]
    with pytest.raises(ValueError, match="mounted public prerequisite"):
        dialogues.build_dialogue_followups(policy, {11: scene}, previous)
