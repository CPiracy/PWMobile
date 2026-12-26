"""Check that the level-20 survey keeps both the rank proof and its own action."""

import struct
from types import SimpleNamespace

import pytest
from attach_quest_attuned_vein import VeinRoute, followups

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MissionArea
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize("socket_kind", ["socket", "deliver"])
def test_survey_requires_a_socket_lesson_and_a_separate_level_gated_visit(socket_kind):
    """Compile both objectives only after an authoritative socket lesson."""
    start = (0.25, 2.5, 0.25)
    site = (1.25, 2.5, 0.25)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    scene = Scene(
        11,
        start,
        ground=PoleGrid(header + cell * 3),
        require_ground_contact=True,
        npcs=(SceneNpc(1230, 5657, start, 1, 1),),
    )
    previous = {
        1964: SimpleNamespace(
            item_operation=SimpleNamespace(kind=socket_kind),
            turn_in_npc=SimpleNamespace(scene_class=11, area=MissionArea(start, 0.2), data_id=5657),
        ),
        2059: SimpleNamespace(copy_scene=object(), scene_class=11),
    }
    policy = VeinRoute(
        socket_mission=1964,
        report_mission=1953,
        survey_mission=480,
        trial_mission=2059,
        rank_id=2,
        cultivation=21,
        minimum_level=20,
        radius=0.2,
        position=list(site),
    )
    rewards = {1953: {"silver": 150}, 480: {"experience": 26, "silver": 7}}
    if socket_kind != "socket":
        with pytest.raises(ValueError, match="socket lesson"):
            followups(policy, {11: scene}, previous, rewards)
        return

    report, survey = followups(policy, {11: scene}, previous, rewards)

    assert report["action"] == {"reach_cultivation": 21, "cultivation_trial_id": 2059}
    assert report["prerequisite_id"] == 1964
    assert survey["prerequisite_id"] == 1953
    assert survey["access"] == {"min_level": 20}
    assert survey["action"] == {"position": list(site), "radius": 0.2, "requires_interaction": True}
    assert (survey["experience"], survey["silver"]) == (26, 7)
