"""Verify native damage, mana and restoration in the same transaction as quest progress."""

from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture

from pwm.db import missions as mission_store
from pwm.db import roles as role_store
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import load_bag

SCENE = 820321
FIGHT, RECOVERY, RANK_REPORT = 8120, 8121, 8122
GUIDE, OPPONENT, POTION = 91, 92, 6000
GROUND = (0, 0, 0)
CONTACT = {"data_id": GUIDE, "position": list(GROUND), "radius": 2}
MAP = Scene(SCENE, GROUND, npcs=(SceneNpc(10, GUIDE, GROUND, 1, 1), SceneNpc(20, OPPONENT, (1, 0, 0), 1, 2)))
QUESTS = [
    {
        "mission_id": FIGHT,
        "scene_class": SCENE,
        "npc": CONTACT,
        "prerequisite_id": None,
        "action": {"loot": {"npc_data_id": OPPONENT, "count": 1, "per_defeat": 1, "personal_targets": True}},
    },
    {
        "mission_id": RECOVERY,
        "scene_class": SCENE,
        "npc": CONTACT,
        "prerequisite_id": FIGHT,
        "action": {
            "item_operation": {
                "kind": "heal",
                "item_id": POTION,
                "count": 1,
                "source_id": POTION,
                "scene_class": SCENE,
                "issue_at_accept": True,
                "entry_injury": 20,
            }
        },
    },
    {
        "mission_id": RANK_REPORT,
        "scene_class": SCENE,
        "npc": CONTACT,
        "prerequisite_id": FIGHT,
        "access": {"min_level": 3},
        "action": {"reach_cultivation": 11, "cultivation_trial_id": FIGHT},
    },
]
ITEM = {"max_stack": 10, "bound": True, "restore_hp": 35, "cooldown_id": 7, "cooldown_ms": 1000}


@pytest.mark.parametrize(
    "followups, hp, damage",
    (([], 45, (10, 10, 25)), ([42002, 42003], 15, (10, 4, 1)), ([42002, 42003], 8, (7, 0, 1))),
)
def test_power_and_recovery_commit_once(followups, hp, damage):
    """Use both native skill patterns, reject early finishes, and require restored HP."""
    attacks = {
        "profession": 1,
        "skill_id": 42001,
        "followup_skill_ids": followups,
        "min_level": 1,
        "damage": 10,
        "radius": 2.5,
        "cooldown_ms": 1,
    }
    combat = {
        "attacks": [attacks],
        "targets": [
            {
                "scene_class": SCENE,
                "server_id": 20,
                "hp": hp,
                "requires_mission": FIGHT,
                "power_combo": {"damage_bonus": 25, "mana_cost": 4},
            }
        ],
    }
    case = fixture.GlobalGameTest()
    case.setUp()
    rank = {
        "rank_id": 1,
        "level": 11,
        "camp": -1,
        "trial_missions": [FIGHT],
        "public_trials": [{"mission_id": FIGHT, "min_role_level": 3, "professions": [1]}],
    }
    try:
        with (
            patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
            case.serve(
                MAP,
                quest=QUESTS,
                combat=combat,
                starting_stats=fixture.LAB_STARTING_STATS,
                bag={"slots": 3, "items": {str(POTION): ITEM}},
                game_factory=partial(GlobalGameServer, cultivation={"ranks": [rank]}),
            ) as (_, game),
        ):
            role = game.create_role("local", "Empowered", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            witness = game.create_role("local", "Witness", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            scene = game.scenes[SCENE]
            fight, recovery, report = (game.missions[key] for key in (FIGHT, RECOVERY, RANK_REPORT))
            assert game.change_mission("local", role, report, commit=False) is None
            assert game.change_mission("local", role, fight, commit=False) is not None
            skills = [42001, *followups] if followups else [42001] * 3

            def strike(skill):
                """Send the next attack outside the previous attack's cooldown."""
                clock.return_value += 1_000_000_000
                return game.attack("local", role, scene, skill, 20)

            if followups:
                assert strike(followups[-1]) is None
            for skill, expected in zip(skills[:2], damage[:2], strict=True):
                assert strike(skill)[0][0][2] == expected
            assert game.change_mission("local", role, fight, commit=True) is None
            with game.world.transaction(write=True) as db:
                assert mission_store.current_copy_event(db, role, FIGHT) == 2
                role_store.save_stats(db, role, mp=3)
            assert strike(skills[-1]) is None
            with game.world.transaction(write=True) as db:
                assert mission_store.current_copy_event(db, role, FIGHT) == 2
                role_store.save_stats(db, role, mp=10)
            assert strike(skills[-1])[0][0][1:3] == (0, damage[-1])
            assert game.role("local", role)["mp"] == 6
            assert strike(skills[-1]) is None
            assert game.earned_cultivation_level(role) == 0
            assert game.change_mission("local", role, fight, commit=True) is not None
            assert game.role("local", role)["level"] == 1
            assert game.earned_cultivation_level(role) == 0
            assert game.change_mission("local", role, report, commit=False) is None
            with game.world.transaction(write=True) as db:
                role_store.save_stats(db, role, level=3)
                role_store.save_stats(db, witness, level=3)
            assert game.earned_cultivation_level(role) == 11
            assert game.earned_cultivation_level(witness) == 0
            assert game.change_mission("local", witness, report, commit=False) is None
            assert game.change_mission("local", role, report, commit=False) is not None
            assert game.change_mission("local", role, report, commit=True) is not None
            assert game.change_mission("local", role, report, commit=True) is None
            added = game.change_mission("local", role, recovery, commit=False, contact_scene=scene)
            assert added is not None and added.changed_role["max_hp"] - added.changed_role["hp"] == 20
            with game.world.transaction() as db:
                [stack] = load_bag(db, role).values()
            assert game.change_mission("local", role, recovery, commit=False, contact_scene=scene) is None
            assert game.change_mission("local", role, recovery, commit=True) is None
            with game.world.transaction(write=True) as db:
                role_store.save_stats(db, role, hp=added.changed_role["max_hp"])
            assert game.use_inventory_item("local", role, stack.guid) is None
            with game.world.transaction(write=True) as db:
                assert list(load_bag(db, role).values()) == [stack]
                assert mission_store.active_objective_count(db, role, RECOVERY) == 0
                role_store.save_stats(db, role, hp=added.changed_role["hp"])
            used = game.use_inventory_item("local", role, stack.guid)
            assert used[0]["item_mission_progress"] == [(RECOVERY, 1, True)]
            assert used[0]["hp"] == used[0]["max_hp"]
            assert game.use_inventory_item("local", role, stack.guid) is None
            assert game.change_mission("local", role, recovery, commit=True) is not None
            assert game.change_mission("local", role, recovery, commit=True) is None
    finally:
        case.doCleanups()
