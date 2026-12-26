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
    "action": {"loot": {"npc_data_id": 2002, "count": 1, "per_defeat": 1}},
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


@pytest.mark.parametrize(
    ("daily", "personal", "target_id", "possible"),
    [
        (True, False, 2002, True),
        (True, False, 2003, False),
        (False, False, 2002, False),
        (True, True, 2002, False),
    ],
)
def test_shared_population_only_supplies_matching_daily_field_objectives(daily, personal, target_id, possible):
    """Match strict validation to the shared victory dispatch used by the game server."""
    scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(1002, target_id, (1, 0, 0), 1, 2),))
    scenes = {scene.class_id: scene}
    objective = dict(QUEST["action"]["loot"], count=500, personal_targets=personal)
    missions = parse_missions([dict(QUEST, turn_in_npc=GUIDE, repeat_daily=daily, action={"loot": objective})])
    _, targets, _ = parse_combat(
        {"attacks": [ATTACK], "targets": [dict(TARGET, shared_respawn_ms=12000)]}, scenes, missions
    )
    assert bool(mission_loot_gaps(missions, scenes, targets, fixed_instance_scenes={11})) is not possible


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


@pytest.mark.parametrize(
    ("block", "alternative", "possible"),
    [
        ("copy", False, False),
        ("mission", False, False),
        ("earlier", False, False),
        ("profession", False, False),
        ("copy", True, True),
        ("earlier", True, True),
        ("none", False, True),
    ],
)
def test_starter_loot_requires_a_gate_compatible_with_the_active_objective(block, alternative, possible):
    """Require a viable route to a gated enemy while the starter is active.

    Args:
        block: Admission condition placed on the gate or its prerequisite.
        alternative: Include an independent source or a second prerequisite.
        possible: Whether the starter can obtain its loot.
    """
    scene = Scene(
        11,
        (0, 0, 0),
        start_professions=(1,),
        npcs=(SceneNpc(1002, 2002, (1, 0, 0), 1, 2), SceneNpc(1003, 2002, (2, 0, 0), 1, 2)),
    )
    trial = Scene(22, (0, 0, 0), exit_to=11, npcs=(SceneNpc(2001, 3001, (0, 0, 0), 1, 2),))
    starter = dict(QUEST, npc=None, start_professions=[1], turn_in_npc=GUIDE)
    previous = dict(PREVIOUS, excluded_missions=[901] if block == "earlier" else [])
    battle = {
        "mission_id": 902,
        "scene_class": 11,
        "npc": GUIDE,
        "excluded_missions": [901] if block == "mission" else [],
        "action": {
            "copy_scene": {
                "scene_class": 22,
                "min_level": 1,
                "profession": 2 if block == "profession" else 1,
                "excluded_missions": [901] if block == "copy" else [],
                "defeat_targets": [2001],
                "return_position": [0, 0, 0],
            }
        },
    }
    targets = [dict(TARGET, requires_mission=902), dict(TARGET, scene_class=22, server_id=2001, requires_mission=902)]
    if block == "earlier" and alternative:
        battle["prerequisite_any_of"] = [900, 899]
    else:
        battle["prerequisite_id"] = 900
        if alternative:
            targets.append(dict(TARGET, server_id=1003))
    options = {
        "quest": [starter, ROOT, ALTERNATIVE, previous, battle],
        "extra_scenes": (trial,),
        "combat": {"attacks": [ATTACK], "targets": targets},
    }
    gaps = acceptance_gaps(scene, options)
    assert any("mission 901 has no possible private defeat source" in gap for gap in gaps) is not possible


def test_starter_loot_capacity_respects_the_profession_of_a_gated_source():
    """Only add a second gated defeat for the profession admitted by that gate."""
    scene = Scene(
        11,
        (0, 0, 0),
        start_professions=(1, 2),
        npcs=(SceneNpc(1002, 2002, (1, 0, 0), 1, 2), SceneNpc(1003, 2002, (2, 0, 0), 1, 2)),
    )
    starter = dict(
        QUEST,
        npc=None,
        start_professions=[1, 2],
        turn_in_npc=GUIDE,
        action={"loot": {"npc_data_id": 2002, "count": 2, "per_defeat": 1}},
    )
    gate = dict(
        ROOT,
        mission_id=899,
        prerequisite_id=898,
        npc=None,
        action={"position": [0, 0, 0], "radius": 1, "requires_interaction": True},
        client_accept={"logic_id": 900001, "min_level": 1, "profession": 1},
        turn_in_npc=GUIDE,
    )
    options = {
        "quest": [starter, ROOT, gate],
        "combat": {
            "attacks": [ATTACK],
            "targets": [
                dict(TARGET, requires_mission=901),
                dict(TARGET, server_id=1003, requires_mission=gate["mission_id"]),
            ],
        },
    }
    gaps = [gap for gap in acceptance_gaps(scene, options) if "loot units" in gap]
    assert gaps == [
        "--game-combat: mission 901 can supply at most 1 of 2 loot units from private defeats in scene 11 for profession 2"
    ]


@pytest.mark.parametrize("kind", ["loot", "battle"])
@pytest.mark.parametrize(("admitted", "missing"), [([1], []), ([0, 1], [0]), ([1, 2, 0], [0, 2])])
def test_preflight_checks_basic_attacks_only_for_reachable_professions(kind, admitted, missing):
    """Check that the configured starter route can supply its required defeats.

    Args:
        kind: Type of encounter that requires a basic attack.
        admitted: Professions allowed through the prerequisite.
        missing: Admitted professions lacking a basic attack.
    """
    scene = Scene(11, (0, 0, 0), start_professions=(0, 1, 2), npcs=(SceneNpc(1002, 2002, (1, 0, 0), 1, 2),))
    start = dict(INSTANT, npc=None, start_professions=admitted, turn_in_npc=GUIDE)
    quest = dict(QUEST, prerequisite_id=903)
    target = TARGET | {"requires_mission": 901}
    options = {"quest": [start, quest], "combat": {"attacks": [ATTACK], "targets": [target]}}
    if kind == "battle":
        trial = Scene(185, (0, 0, 0), exit_to=11, npcs=scene.npcs)
        options["extra_scenes"] = (trial,)
        target["scene_class"] = 185
        quest["action"] = {
            "copy_scene": {
                "scene_class": 185,
                "min_level": 1,
                "professions": [0, 1, 2],
                "excluded_missions": [],
                "defeat_targets": [1002],
                "return_position": [0, 0, 0],
            }
        }
    gaps = [gap for gap in acceptance_gaps(scene, options) if "basic attack" in gap]
    expected = ", ".join(map(str, missing))
    assert gaps == ([f"--game-combat: mission 901 lacks a basic attack for professions {expected}"] if missing else [])
