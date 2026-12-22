"""Check combat required before a profile's mandatory level gate."""

import struct
from dataclasses import replace

import pytest

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.db import missions
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.navigation import PoleGrid


def gated_profile(attack_min, kind, indirect=False, alternative=False):
    """Build a level-two gate whose required route contains one synthetic encounter."""
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    position = (0.25, 2.5, 0.25)
    guide = {"data_id": 3001, "position": list(position), "radius": 1}
    target = SceneNpc(7001, 2001, position, 1, 3)
    scene = Scene(
        11,
        position,
        ground=ground,
        require_ground_contact=True,
        recovery_point=position,
        start_professions=(1,),
        intro_cutscene=110,
        npcs=(target,) if kind == "loot" else (),
    )
    quest = dict(
        mission_id=901,
        scene_class=11,
        npc=guide,
        prerequisite_id=900,
        action={"loot": {"npc_data_id": target.data_id, "count": 1, "per_defeat": 1}},
    )
    options = {
        "quest": [
            {
                "mission_id": 900,
                "scene_class": 11,
                "npc": None,
                "start_professions": [1],
                "turn_in_npc": guide,
                "action": {"complete_on_accept": True},
            },
            quest,
        ],
        "starting_stats": {
            "1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1},
        },
        "progression": {
            "automatic": {
                "max_auto_level": 2,
                "server_level": 3,
                "levels": {"1": {"exp_required": 2, "stat_increases_by_profession": {"1": {"strength": 1}}}},
            },
            "2": {"exp_required": 2, "stat_increases": {"strength": 1}},
        },
        "level_gate": {
            "max_auto_level": 2,
            "server_level": 3,
            "season_prepare_start_level": 3,
            "unlock_time": 1,
            "required_mission": 901,
        },
        "combat": {
            "attacks": [
                {
                    "profession": 1,
                    "skill_id": 1701,
                    "min_level": attack_min,
                    "damage": 10,
                    "radius": 1,
                    "cooldown_ms": 1000,
                }
            ],
            "targets": [{"scene_class": 11, "server_id": target.server_id, "hp": 1, "requires_mission": 901}],
        },
        "recovery_cast_ms": 6000,
    }
    if kind == "battle":
        trial = Scene(
            22,
            position,
            ground=ground,
            require_ground_contact=True,
            recovery_point=position,
            exit_to=11,
            npcs=(target,),
        )
        options["extra_scenes"] = (trial,)
        options["combat"]["targets"][0]["scene_class"] = trial.class_id
        quest["action"] = {
            "copy_scene": {
                "scene_class": trial.class_id,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "defeat_targets": [target.server_id],
                "return_position": list(position),
            }
        }
    if indirect:
        options["quest"].append(
            {
                "mission_id": 902,
                "scene_class": 11,
                "npc": guide,
                "prerequisite_any_of": [900, 901] if alternative else [901],
                "action": {"complete_on_accept": True},
            }
        )
        options["level_gate"]["required_mission"] = 902
    return scene, options


@pytest.mark.parametrize("kind", ["loot", "battle"])
@pytest.mark.parametrize(
    ("attack_min", "indirect", "alternative", "blocked"),
    [(2, False, False, False), (3, False, False, True), (3, True, False, True), (3, True, True, False)],
)
def test_level_gate_requires_a_combat_route_below_its_limit(attack_min, kind, indirect, alternative, blocked):
    """Reject a mandatory encounter requiring a higher attack level, preserving a known bypass."""
    scene, options = gated_profile(attack_min, kind, indirect, alternative)
    required = options["level_gate"]["required_mission"]
    gaps = acceptance_gaps(scene, options)
    assert (f"Level gate: mission {required} has no route at or below level 2 for profession 1" in gaps) is blocked


@pytest.mark.parametrize("kind", ["loot", "battle"])
@pytest.mark.parametrize(
    ("attack_min", "growth", "blocked"),
    [
        (1, "none", False),
        (2, "none", True),
        (2, "manual", False),
        (2, "later_manual", True),
        (2, "automatic", False),
        (2, "other_profession", True),
        (2, "later_automatic", True),
        (2, "mixed", False),
    ],
)
def test_level_one_encounter_needs_an_attack_or_first_progression_step(attack_min, growth, blocked, kind):
    """Flag an encounter whose profession cannot ever unlock its basic attack.

    Args:
        attack_min: Authored minimum level of the basic attack.
        growth: Configured automatic or manual progression variant.
        blocked: Whether a first transition from level one is missing.
        kind: Type of encounter requiring the attack.
    """
    scene, options = gated_profile(attack_min, kind)
    options.pop("level_gate")
    automatic = options.pop("progression")["automatic"]
    manual = {"exp_required": 2, "stat_increases": {"strength": 1}}
    if growth in ("manual", "mixed"):
        options["progression"] = {"1": manual}
    elif growth == "later_manual":
        options["progression"] = {"2": manual}
    if growth in ("other_profession", "mixed"):
        automatic["levels"]["1"]["stat_increases_by_profession"] = {"2": {"strength": 1}}
    if growth == "later_automatic":
        automatic["max_auto_level"] = 3
        automatic["levels"]["2"] = automatic["levels"].pop("1")
    if growth in ("automatic", "other_profession", "later_automatic", "mixed"):
        options.setdefault("progression", {})["automatic"] = automatic
    diagnostic = (
        "--game-combat: mission 901 has a basic attack above level 1 with no level-1 transition for professions 1"
    )
    assert (diagnostic in acceptance_gaps(scene, options)) is blocked


@pytest.mark.parametrize("kind", ["loot", "battle"])
def test_locked_attack_is_reported_only_for_admitted_profession(kind):
    """Keep the other profession's unreachable branch out of the attack diagnostic.

    Args:
        kind: Type of encounter requiring the attack.
    """
    scene, options = gated_profile(2, kind)
    scene = replace(scene, start_professions=(1, 2))
    for key in ("progression", "level_gate"):
        options.pop(key)
    options["combat"]["attacks"].append(options["combat"]["attacks"][0] | {"profession": 2, "skill_id": 1702})
    diagnostics = [gap for gap in acceptance_gaps(scene, options) if "basic attack" in gap]
    assert diagnostics == [
        "--game-combat: mission 901 has a basic attack above level 1 with no level-1 transition for professions 1"
    ]


@pytest.mark.parametrize("attack_min", [1, 2])
def test_runtime_without_progression_keeps_new_role_at_level_one(attack_min, tmp_path):
    """Verify the impossible attack threshold on a fresh synthetic role.

    Args:
        attack_min: Configured level threshold.
        tmp_path: Disposable local account store.
    """
    source, options = gated_profile(attack_min, "loot")
    for key in ("progression", "level_gate", "recovery_cast_ms"):
        options.pop(key)
    with (
        LocalWorldServer(
            tmp_path / "no-progression.sqlite3", port=0, accounts={"local": "local-combat-level-test-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "StartEncounter", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[900], commit=True) is not None
        assert not game.grant_experience("local", role, 10)
        assert game.advance_level("local", role) is None
        state = game.role("local", role)
        assert state["level"] == 1
        assert (game.basic_attack_for(state) is not None) is (attack_min == 1)
        assert game.change_mission("local", role, game.missions[901], commit=False) is not None
        assert (game.attack("local", role, source, 1701, 7001) is not None) is (attack_min == 1)


def admission_profile(kind, level):
    """Build a synthetic client or ordinary NPC copy admission at the given level.

    Args:
        kind: Client interaction or copy admission.
        level: Minimum level for acceptance.

    Returns:
        Entry scene and game options without progression.
    """
    scene, options = gated_profile(1, "battle" if kind == "copy" else "loot")
    for key in ("progression", "level_gate"):
        options.pop(key)
    quest = options["quest"][1]
    if kind == "copy":
        quest["action"]["copy_scene"]["min_level"] = level
    else:
        options.pop("combat")
        quest.update(
            turn_in_npc=quest["npc"],
            npc=None,
            action={"position": list(scene.spawn), "radius": 1, "requires_interaction": True},
            client_accept={"logic_id": 501, "min_level": level, "profession": 1},
        )
    return scene, options


@pytest.mark.parametrize("kind", ["client", "copy"])
@pytest.mark.parametrize(
    ("level", "growth", "blocked"),
    [
        (1, "none", False),
        (2, "none", True),
        (2, "manual", False),
        (2, "automatic", False),
        (2, "other_profession", True),
    ],
)
def test_fresh_mission_admission_requires_a_first_level_transition(kind, level, growth, blocked):
    """Require a first step for any directly accepted mission above the initial level.

    Args:
        kind: Authored mission acceptance route.
        level: Authored minimum character level.
        growth: Configured path to the next level.
        blocked: Whether a first transition is impossible for this profession.
    """
    scene, options = admission_profile(kind, level)
    scene = replace(scene, start_professions=(1, 2))
    if growth == "manual":
        options["progression"] = {"1": {"exp_required": 2, "stat_increases": {"strength": 1}}}
    elif growth in ("automatic", "other_profession"):
        profession = "1" if growth == "automatic" else "2"
        options["progression"] = {
            "automatic": {
                "max_auto_level": 2,
                "server_level": 2,
                "levels": {"1": {"exp_required": 2, "stat_increases_by_profession": {profession: {"strength": 1}}}},
            }
        }
    diagnostic = "Mission 901: fresh-character admission requires level 2 with no level-1 transition for professions 1"
    assert [gap for gap in acceptance_gaps(scene, options) if "fresh-character admission" in gap] == (
        [diagnostic] if blocked else []
    )


@pytest.mark.parametrize("kind", ["client", "copy"])
@pytest.mark.parametrize("level", [1, 2])
def test_runtime_direct_admission_of_fresh_roles(kind, level, tmp_path):
    """Confirm the actual acceptance transaction for an unprogressed character.

    Args:
        kind: Authored mission acceptance route.
        level: Authored minimum character level.
        tmp_path: Disposable local account store.
    """
    source, options = admission_profile(kind, level)
    options.pop("recovery_cast_ms")
    with (
        LocalWorldServer(
            tmp_path / "admission.sqlite3", port=0, accounts={"local": "local-synthetic-admission-test-only"}
        ) as web,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "Admission", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[900], commit=True) is not None
        assert game.role("local", role)["level"] == 1
        assert (game.change_mission("local", role, game.missions[901], commit=False) is not None) is (level == 1)
        with web.transaction() as session:
            assert missions.mission_stage(session, role, 901) == (missions.ACCEPTED if level == 1 else None)


def test_copy_with_automatic_acceptance_is_not_diagnosed_as_direct_admission(tmp_path):
    """Keep automatically assigned copies out of the direct acceptance check.

    Args:
        tmp_path: Disposable local account store.
    """
    source, options = admission_profile("copy", 2)
    options["quest"][0]["auto_accept_next"] = 901
    assert not any("fresh-character admission" in gap for gap in acceptance_gaps(source, options))
    options.pop("recovery_cast_ms")
    with (
        LocalWorldServer(
            tmp_path / "automatic-copy.sqlite3", port=0, accounts={"local": "local-synthetic-admission-test-only"}
        ) as web,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "Automatic", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[900], commit=True) is not None
        assert game.role("local", role)["level"] == 1
        with web.transaction() as session:
            assert missions.mission_stage(session, role, 901) == missions.ACCEPTED


@pytest.mark.parametrize("kind", ["loot", "battle"])
@pytest.mark.parametrize("attack_min", [2, 3])
def test_runtime_cannot_use_an_attack_unlocked_above_the_gate(kind, attack_min, tmp_path):
    """Verify that even enough experience cannot bypass the required turn-in or basic attack check."""
    source, options = gated_profile(attack_min, kind)
    options.pop("recovery_cast_ms")
    with (
        LocalWorldServer(
            tmp_path / "gate.sqlite3", port=0, accounts={"local": "local-combat-level-gate-synthetic"}
        ) as web,
        GlobalGameServer(web, 0, source, send_mask=b"fixture", **options) as game,
    ):
        role = game.create_role("local", "GateEncounter", {2: 0, 3: 1}, [])["id"]
        assert game.change_mission("local", role, game.missions[900], commit=True) is not None
        assert game.grant_experience("local", role, 10)
        state = game.role("local", role)
        assert state["level"] == 2 and state["experience"] >= 2
        assert game.advance_level("local", role) is None
        quest = game.missions[901]
        assert game.change_mission("local", role, quest, commit=False) is not None
        destination = source
        if kind == "battle":
            destination = game.scenes[quest.copy_scene.scene_class]
            state = game.role("local", role)
            with web.transaction(write=True) as db:
                assert quest.copy_scene.admits(db, state)
                game.save_copy_position(db, "local", state, destination)
        attack = game.attack("local", role, destination, 1701, 7001)
        if attack_min == 3:
            assert attack is None
            assert game.basic_attack_for(game.role("local", role)) is None
            assert game.change_mission("local", role, quest, commit=True) is None
            assert game.advance_level("local", role) is None
            with web.transaction() as db:
                assert missions.mission_stage(db, role, 901) == missions.ACCEPTED
        else:
            assert attack is not None
            assert game.change_mission("local", role, quest, commit=True) is not None
            assert game.advance_level("local", role)["level"] == 3
