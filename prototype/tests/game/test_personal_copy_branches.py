"""Exercise distinct checked quests sharing one personal map template."""

from dataclasses import replace

import pytest
from test_mission_area_prerequisite import CITY, PRIVATE, RECIPIENT, SPAWN, scenes

from pwm.game.global_missions import parse_copy_events, parse_missions, register_copy_route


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


@pytest.mark.parametrize("duration", [2, 6])
def test_copy_event_can_require_a_validated_stationary_interval(duration):
    """Use the verified copy contact for an optional timed interaction."""
    (event,) = parse_copy_events(
        [{"interaction": {"position": list(SPAWN), "radius": 0.2, "seconds": duration}}],
        7631,
    )
    assert event.interaction.position == SPAWN
    assert event.interaction.seconds == duration


@pytest.mark.parametrize("duration", [0, -1, True, 900])
def test_copy_event_rejects_invalid_stationary_intervals(duration):
    """A malformed time cannot fall back to a normal instant interaction."""
    with pytest.raises(ValueError):
        parse_copy_events(
            [{"interaction": {"position": list(SPAWN), "radius": 0.2, "seconds": duration}}],
            7631,
        )


def test_confirmed_scripted_roster_can_settle_after_return():
    """Allow a checked copy roster with a native automatic report at the source."""
    quest = parse_missions(
        [
            {
                "mission_id": 7633,
                "scene_class": CITY,
                "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.2},
                "turn_in_on_return": True,
                "action": {
                    "copy_scene": {
                        "scene_class": PRIVATE,
                        "min_level": 1,
                        "profession": 1,
                        "excluded_missions": [],
                        "return_position": list(SPAWN),
                        "defeat_targets": [6004, 6005],
                        "target_groups": [[6004, 6005]],
                        "events": [{"interaction": {"position": list(RECIPIENT), "radius": 0.2}}],
                    }
                },
            }
        ]
    )[7633]
    assert quest.turn_in_on_return and quest.defeat_group_sizes == (2,)
