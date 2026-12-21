"""Reject authored quests with no possible defeat credit before strict acceptance."""

import pytest

from pwm.config.acceptance import acceptance_gaps
from pwm.config.models import Loot
from pwm.game.global_combat import mission_loot_gaps, parse_combat
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import parse_missions

GUIDE = {"data_id": 2001, "position": [0, 0, 0], "radius": 1}
QUEST = {
    "mission_id": 901,
    "scene_class": 11,
    "npc": GUIDE,
    "action": {"loot": {"npc_data_id": 2002, "count": 2, "per_defeat": 1}},
}
ROOT = dict(QUEST, mission_id=898, action={"position": [0, 0, 0], "radius": 1}, prerequisite_id=None)
PREVIOUS = dict(ROOT, mission_id=900, prerequisite_id=898)
ALTERNATIVE = dict(PREVIOUS, mission_id=899)
FOLLOWING = dict(PREVIOUS, mission_id=902, prerequisite_id=901)
INSTANT = dict(ROOT, mission_id=903, action={"complete_on_accept": True})
ATTACK = {"profession": 1, "skill_id": 1701, "min_level": 1, "damage": 1, "radius": 1, "cooldown_ms": 1000}
TARGET = {"scene_class": 11, "server_id": 1002, "hp": 1}


@pytest.mark.parametrize(
    ("target", "mission", "possible"),
    [
        (None, {}, False),
        ({"server_id": 1003}, {}, False),
        ({"scene_class": 22, "server_id": 2201}, {}, False),
        ({"shared_respawn_ms": 1000}, {}, False),
        ({"requires_mission": 900}, {"prerequisite_id": 900}, False),
        ({"requires_mission": 898}, {"prerequisite_any_of": [899, 900]}, False),
        ({"requires_mission": 902}, {}, False),
        ({"requires_mission": 903}, {}, False),
        ({"requires_mission": 901}, {}, True),
        ({}, {}, True),
        ({"requires_mission": 900}, {"prerequisite_any_of": [899, 900]}, True),
        ({"requires_mission": 899}, {"prerequisite_id": 900}, True),
        ({"scene_class": 22, "server_id": 2201}, {"scene_class": 22}, True),
    ],
)
def test_acceptance_requires_a_possible_loot_source(target, mission, possible):
    """Treat only proved unreachable defeat sources as missing acceptance data.

    Args:
        target: Combat target overrides, or None when no combat is configured.
        mission: Quest prerequisite or scene overrides.
        possible: Whether this profile has a potential source of defeat credit.
    """
    scene = Scene(
        11,
        (0, 0, 0),
        npcs=(
            SceneNpc(1001, 2001, (0, 0, 0), 1, 1),
            SceneNpc(1002, 2002, (1, 0, 0), 1, 2),
            SceneNpc(1003, 2003, (2, 0, 0), 1, 2),
        ),
    )
    room = Scene(
        22, (0, 0, 0), exit_to=11, npcs=(SceneNpc(2200, 2001, (0, 0, 0), 1, 1), SceneNpc(2201, 2002, (1, 0, 0), 1, 2))
    )
    quest = QUEST | mission
    if not {"prerequisite_id", "prerequisite_any_of"} & quest.keys():
        quest = quest | {"prerequisite_id": 900}
    options = {"quest": [ROOT, ALTERNATIVE, PREVIOUS, quest, FOLLOWING, INSTANT], "extra_scenes": (room,)}
    if target is not None:
        options["combat"] = {"attacks": [ATTACK], "targets": [TARGET | target]}
    gaps = acceptance_gaps(scene, options)
    missing = [gap for gap in gaps if "mission 901" in gap and "loot" in gap]
    assert bool(missing) is not possible


def test_isolated_combat_parser_allows_a_partially_authored_quest():
    """Keep the ordinary parser usable for isolated tests without a combat profile."""
    missions = parse_missions(QUEST)
    assert parse_combat(None, {}, missions) == ({}, {}, {})


def test_preflight_validates_the_same_world_loot_rules_as_the_game():
    """Retain an eligible private quest source alongside an unrelated shared drop."""
    scene = Scene(
        11,
        (0, 0, 0),
        npcs=(
            SceneNpc(1001, 2001, (0, 0, 0), 1, 1),
            SceneNpc(1002, 2002, (1, 0, 0), 1, 2),
            SceneNpc(1003, 2003, (2, 0, 0), 1, 2),
        ),
    )
    options = {
        "quest": QUEST,
        "scene_players": True,
        "combat": {
            "attacks": [ATTACK],
            "targets": [
                TARGET | {"requires_mission": 901},
                TARGET
                | {
                    "server_id": 1003,
                    "shared_respawn_ms": 1000,
                    "min_solo_drop_level": 1,
                },
            ],
        },
    }
    loot = {2003: Loot(items=[{"id": 9, "quantity": 1}])}
    assert not any("mission 901" in gap and "loot" in gap for gap in acceptance_gaps(scene, options, loot=loot))


@pytest.mark.parametrize("alternative", [False, True])
def test_loot_source_check_follows_deep_prerequisites(alternative):
    """Distinguish a required gate from a bypass in a deep quest chain.

    Args:
        alternative: Whether the final quest also has a route bypassing the gate.
    """
    depth = 1500
    gate = depth // 2
    profiles = [dict(ROOT, mission_id=key, prerequisite_id=key - 1 or None) for key in range(1, depth)]
    final = dict(QUEST, mission_id=depth)
    if alternative:
        final["prerequisite_any_of"] = [1, depth - 1]
    else:
        final["prerequisite_id"] = depth - 1
    missions = parse_missions([*profiles, final])
    scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(1002, 2002, (1, 0, 0), 1, 2),))
    scenes = {scene.class_id: scene}
    _, targets, _ = parse_combat(
        {"attacks": [ATTACK], "targets": [TARGET | {"requires_mission": gate}]}, scenes, missions
    )
    gaps = mission_loot_gaps(missions, scenes, targets)
    assert bool(gaps) is not alternative
