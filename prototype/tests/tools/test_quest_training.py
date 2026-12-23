"""Verify the client training segment that leads to a server battle objective."""

import pytest
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from quest_batch_routes import Admissions, resolve_routes

from pwm.config.mission_rules import Rule, authored_predecessors
from pwm.config.mission_training import training_contacts


@pytest.fixture
def lesson():
    """Create one class branch with two presentation steps and a server combat report."""
    graph = {
        10: (False, {"NextHeroMisID0": 11, "NextBetaMisID0": 15}, (2, 3)),
        11: (True, {"NextMisID0": 12}, (2, 7)),
        12: (True, {"NextMisID0": 13}, (2, 13)),
        13: (True, {"NextMisID0": 14}, (2, 13)),
        14: (False, {}, (2, 13)),
        15: (False, {}, (2, 7)),
    }
    rows = {
        key: dict(
            AutoAccept=str(int(key != 11)),
            AutoComit=str(int(key != 14)),
            AutoAcceptTrigerType="1",
            ScriptID="45",
            EventTriggerID="-1",
            LogicID1="-1",
            LogicID2="-1",
            AceptIsFly="0",
            ComitIsFly="0",
            TarPosIsFly0="0",
            AceptNpcDataID="-1",
            TarNpcDataID0="-1",
            TarNpcSceneID0="21",
            TarPosX0="31.0",
            TarPosY0="41.0",
            TarPosZ0="51.0",
            AceptPosX="10.0",
            AceptPosZ="12.0",
            ComitPosX="10.0",
            ComitPosZ="12.0",
            ComitNpcDataID="-1",
            AceptNpcSceneID="-1",
            ComitNpcSceneID="-1",
        )
        for key in range(11, 15)
    }
    rows[11].update(AceptNpcSceneID="40", AceptNpcDataID="88")
    rows[14].update(ComitNpcSceneID="40", ComitNpcDataID="88")
    policy = Admissions.model_validate(
        {
            "professions": {"NextHeroMisID0": 0, "NextBetaMisID0": 1},
            "practice": {"14": {"min_level": 1, "defeat_targets": [811]}},
        }
    )
    return graph, rows, policy


def test_class_training_compiles_one_real_battle(lesson):
    """Retain the entire ordered presentation and pay only for the final defeat.

    Args:
        lesson: Numeric branch, catalog actions and author battle layout.
    """
    graph, rows, policy = lesson
    route = resolve_routes(graph, {14: rows[14]}, policy, {10, 15}, steps=rows)[14]
    assert route.parents == (10,) and route.blocked is None
    assert route.fields["client_steps"] == [11, 12, 13]
    assert route.fields["branch"] == {"profession": 0, "column": "NextHeroMisID0"}
    goal = Goal(kind="training_defeat", ids=[14], pay="local")
    offer = infer_offer(goal, (2, 13), rows[14], independent=False, conditions=route.fields)
    assert offer_action(goal, offer)["copy_scene"]["defeat_targets"] == [811]
    rule = Rule.model_validate(
        {
            "mission_id": 14,
            "logic_id": 1,
            "limit_id": 14,
            "action": offer_action(goal, offer),
            **offer.model_dump(exclude_defaults=True, exclude={"copy_scene"}),
        }
    )
    assert rule.action.copy_scene.allowed_professions == (0,)
    assert rule.action.copy_scene.excluded_missions == [15]
    assert rule.action.copy_scene.scene_class == 21
    assert policy.remaining({"14": offer}).practice == {}
    assert authored_predecessors(graph, {14: rule}, {10, 15}) == {14: [10]}
    assert training_contacts(14, rule, rows, rows, rows)["AceptNpcDataID"] == "88"
    for step, field, value in (
        (12, "ComitNpcDataID", "99"),
        (12, "TarPosX0", "16"),
        (14, "ComitNpcDataID", "89"),
        (11, "AutoAcceptTrigerType", "2"),
    ):
        conflicting = {**rows, step: rows[step] | {field: value}}
        with pytest.raises(ValueError, match="training contacts"):
            training_contacts(14, rule, conflicting, conflicting, conflicting)
    policy.practice["14"].defeat_targets = [812]
    with pytest.raises(ValueError, match="practice"):
        policy.remaining({"14": offer})
    with pytest.raises(ValueError):
        authored_predecessors(graph, {14: rule}, {10, 12, 15})


@pytest.mark.parametrize(
    "problem", ["cycle", "fork", "mixed_script", "manual", "event", "extra", "secondary", "wrong_class"]
)
def test_ambiguous_training_is_not_a_free_route(lesson, problem):
    """Reject missing or inconsistent evidence anywhere in a training chain.

    Args:
        lesson: Independent training layout with one unambiguous branch.
        problem: Condition that may not be folded into the same battle.
    """
    graph, rows, policy = lesson
    if problem == "cycle":
        graph[11][1]["NextMisID0"] = 11
    elif problem == "fork":
        graph[11][1]["NextMisID1"] = 15
    elif problem == "extra":
        graph[15][1]["NextMisID0"] = 13
    elif problem == "wrong_class":
        policy.professions.pop("NextHeroMisID0")
    else:
        field, value = {
            "mixed_script": ("ScriptID", "44"),
            "manual": ("AutoAccept", "0"),
            "event": ("EventTriggerID", "201"),
            "secondary": ("LogicID1", "12"),
        }[problem]
        rows[12][field] = value
    route = resolve_routes(graph, {14: rows[14]}, policy, {10, 15}, steps=rows)[14]
    assert route.blocked


def test_training_health_is_required_only_for_activated_practice(lesson):
    """Add opponents only for equipped battle rules and never credit a second reward.

    Args:
        lesson: Independent role-specific practice with one target.
    """
    from prepare_quest_world import WorldPlan, prepare_combat_profile

    graph, rows, policy = lesson
    route = resolve_routes(graph, {14: rows[14]}, policy, {10, 15}, steps=rows)[14]
    goal = Goal(kind="training_defeat", ids=[14], pay="local")
    offer = infer_offer(goal, (2, 13), rows[14], independent=False, conditions=route.fields)
    rule = Rule.model_validate(
        {
            "mission_id": 14,
            "logic_id": 1,
            "limit_id": 14,
            "action": offer_action(goal, offer),
            **offer.model_dump(exclude_defaults=True, exclude={"copy_scene"}),
        }
    )
    base = {
        "attacks": [{"profession": 0, "skill_id": 101, "min_level": 1, "damage": 20, "cooldown_ms": 1000, "radius": 3}],
        "targets": [{"scene_class": 17, "server_id": 100, "hp": 20}],
    }
    plan = WorldPlan(layouts=["practice.toml"], mount_min_level={}, practice_target_hp=57)
    assert prepare_combat_profile(base, plan, [])["targets"] == base["targets"]
    result = prepare_combat_profile(base, plan, [rule])
    assert result["targets"] == [
        *base["targets"],
        dict(scene_class=21, server_id=811, hp=57, requires_mission=14, experience=0),
    ]
    with pytest.raises(ValueError, match="health"):
        prepare_combat_profile(base, plan.model_copy(update={"practice_target_hp": None}), [rule])
