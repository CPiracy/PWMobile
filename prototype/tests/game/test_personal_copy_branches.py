"""Exercise distinct checked quests sharing one personal map template."""

from dataclasses import replace

import pytest
from test_mission_area_prerequisite import CITY, PRIVATE, RECIPIENT, SPAWN, scenes

from pwm.game.global_missions import parse_missions, register_copy_route


@pytest.mark.parametrize("personal", [True, False])
def test_two_checked_routes_can_share_only_a_personal_map(personal):
    """Keep ordered scripts separate on a shared template with per-role ownership."""
    public, room = scenes()
    room = replace(room, arrival_only=False, personal_copy=personal, environment_id=1)
    registered = {scene.class_id: scene for scene in (public, room)}
    contact = {"data_id": 602, "position": list(SPAWN), "radius": 0.2}
    quests = parse_missions(
        [
            {
                "mission_id": key,
                "scene_class": CITY,
                "npc": contact,
                "action": {
                    "copy_scene": {
                        "scene_class": PRIVATE,
                        "min_level": 1,
                        "profession": 1,
                        "excluded_missions": [],
                        "return_position": list(SPAWN),
                        "events": [{"interaction": {"position": list(point), "radius": 0.2}}],
                    }
                },
            }
            for key, point in ((7631, SPAWN), (7632, RECIPIENT))
        ]
    )
    scripts = {}
    register_copy_route(quests[7631], registered, scripts, {})
    if not personal:
        with pytest.raises(ValueError, match="unique route"):
            register_copy_route(quests[7632], registered, scripts, {})
        return
    register_copy_route(quests[7632], registered, scripts, {})
    assert tuple(quest.mission_id for quest in scripts[PRIVATE]) == (7631, 7632)
