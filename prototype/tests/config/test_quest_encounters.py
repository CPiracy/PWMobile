"""Require a checked private battle with its own single opponent and report."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

import attach_quest_defeats as authored_encounters
import pytest
import quest_encounters as encounters
from compile_authored_mission_rules import bind_rule
from compile_quest_balance import Goal, offer_action
from compile_quest_batches import infer_offer
from prepare_quest_world import WorldPlan, prepare_combat_profile
from quest_batch_routes import Route

from pwm.config.mission_rules import Rule
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea


def contacts(**changes):
    """Provide an authored ground encounter with separate public contacts.

    Args:
        **changes: Replacements representing unsupported objective shapes.

    Returns:
        The selected numeric objective fields.
    """
    return (
        dict(
            AutoAccept="0",
            AutoAcceptTrigerType="1",
            AutoComit="0",
            EventTriggerID="-1",
            AceptNpcSceneID="13",
            ComitNpcSceneID="13",
            TarNpcSceneID0="52",
            AceptNpcDataID="302",
            ComitNpcDataID="303",
            TarNpcDataID0="409",
            LogicID1="-1",
            LogicID2="-1",
            ScriptID="-1",
            AceptIsFly="0",
            ComitIsFly="0",
            TarPosIsFly0="0",
            AceptPosX="3",
            AceptPosY="8",
            AceptPosZ="2",
            TarPosX0="21",
            TarPosY0="8",
            TarPosZ0="6",
        )
        | changes
    )


GATE = {"min_level": 3, "professions": [1, 4], "any_of": [73]}
ROUTE = Route("direct", parents=(73,))
PLAN = {"hp": 42, "move_speed": 4, "actors": {"81": 3221}}


def test_public_encounter_retains_both_mounted_predecessors(monkeypatch):
    """Check both report approaches and preserve either valid admission in the result."""
    pack = Path(__file__).parents[2] / "config/acceptance/quest-refinement-field-encounter.toml"
    policy = tomllib.loads(pack.read_text(encoding="utf-8"))
    contact = SceneNpc(2005657, 5657, (120.64, 299.48, 72.14), 20, 1)
    scene = SimpleNamespace(
        class_id=11,
        npcs=(contact,),
        spawn=contact.position,
        move_speed=4,
        supports_public_return=True,
        require_ground_contact=True,
        ground=SimpleNamespace(resolve_entry=lambda point: point),
    )
    reports = {453: (120.64, 299.48, 72.14), 959: (120.64, 299.48, 70.0)}
    prior = {
        key: SimpleNamespace(turn_in_npc=SimpleNamespace(scene_class=11, area=MissionArea(point, 0.8)))
        for key, point in reports.items()
    }
    checked = []

    def route(_scene, _origin, area, **_options):
        """Record each requested route endpoint while isolating terrain resolution."""
        checked.append(area.position)
        return [area.position]

    monkeypatch.setattr(authored_encounters, "contact_point", lambda *_: contact.position)
    monkeypatch.setattr(authored_encounters, "route_to", route)
    monkeypatch.setattr(authored_encounters, "dry_step", lambda *_: True)
    rows, _, targets, _ = authored_encounters.build_encounters(policy, {11: scene}, prior)
    assert rows[0]["prerequisite_any_of"] == [453, 959]
    assert set(reports.values()) <= set(checked)
    assert len(targets) == 4


@pytest.mark.parametrize(
    "changes",
    [
        {"AutoAccept": "1"},
        {"AutoComit": "1"},
        {"EventTriggerID": "86"},
        {"LogicID1": "42"},
        {"TarNpcDataID0": "-1"},
        {"ScriptID": "45"},
        {"TarNpcSceneID0": "13"},
        {"ComitIsFly": "1"},
        {"AceptNpcSceneID": "15"},
        {"ComitNpcDataID": "-1"},
    ],
)
def test_reject_unverified_encounter(changes):
    """Refuse a foreign event, script, second objective or unusable contact.

    Args:
        changes: Conflicting source attributes.
    """
    with pytest.raises(ValueError, match="encounter"):
        encounters.encounter_fields(81, 3221, (2, 7), contacts(**changes), ROUTE, GATE)


@pytest.mark.parametrize(
    "route,gate",
    [
        (Route("root"), GATE),
        (Route("direct", parents=(86,)), GATE),
        (ROUTE, None),
        (ROUTE, {"any_of": [73]}),
        (ROUTE, GATE | {"all_of": [21]}),
    ],
)
def test_encounter_needs_matching_admission(route, gate):
    """Preserve the exact earned prerequisite and career gate.

    Args:
        route: Source entry type and prerequisite.
        gate: Independent local admission rule.
    """
    with pytest.raises(ValueError, match="encounter"):
        encounters.encounter_fields(81, 3221, (2, 7), contacts(), route, gate)


def test_automatic_return_requires_matching_report_and_event():
    """Keep automatic settlement exclusive to the one public return contact."""
    row = contacts(
        AutoComit="1", EventTriggerID="81", ComitNpcDataID="302", ComitPosX="3", ComitPosY="8", ComitPosZ="2"
    )
    fields = encounters.encounter_fields(81, 3221, (2, 7), row, ROUTE, GATE)
    goal = Goal(kind="combat_encounter", pay="elite", ids=[81])
    offer = infer_offer(goal, (2, 7), row, independent=False, conditions=fields)
    assert offer.turn_in_on_return and offer.event_id == 81
    action = offer_action(goal, offer)
    template = {"action": action, **offer.model_dump(exclude={"copy_scene"}, exclude_defaults=True)}
    assert bind_rule(template, 1, 1)["turn_in_on_return"]
    with pytest.raises(ValueError, match="self-event"):
        bind_rule(template, 74, 11, mission_id=82)
    Rule(
        mission_id=81,
        limit_id=74,
        logic_id=11,
        action=action,
        access=GATE,
        turn_in_on_return=True,
        event_id=81,
        entry_source="scene",
        return_point="giver",
        correct_contact_height="both",
    )
    for changed in ({"ComitNpcDataID": "303"}, {"ComitPosX": "4"}, {"EventTriggerID": "82"}, {"AutoComit": "0"}):
        with pytest.raises(ValueError, match="encounter"):
            encounters.encounter_fields(81, 3221, (2, 7), row | changed, ROUTE, GATE)


def test_encounter_offer_has_one_gated_battle():
    """Bind the mission opponent once and award no repeatable combat experience."""
    row = contacts()
    fields = encounters.encounter_fields(81, 3221, (2, 7), row, ROUTE, GATE)
    goal = Goal(kind="combat_encounter", pay="elite", ids=[81])
    offer = infer_offer(goal, (2, 7), row, independent=False, conditions=fields)
    action = offer_action(goal, offer)
    assert action["copy_scene"] == {
        "scene_class": 52,
        "excluded_missions": [],
        "min_level": 3,
        "professions": [1, 4],
        "defeat_targets": [3221],
    }
    assert offer.entry_source == "scene" and offer.return_point == "giver"
    world = WorldPlan(layouts=["local.toml"], mount_min_level={}, encounters=PLAN)
    rule = Rule(mission_id=81, limit_id=74, logic_id=11, action=action, access=GATE)
    original = {"server_id": 3211, "scene_class": 13, "hp": 12}
    base = {
        "attacks": [dict(skill_id=1, min_level=1, profession=1, damage=20, cooldown_ms=1000, radius=3)],
        "targets": [original],
    }
    assert prepare_combat_profile(base, world, []) == base
    result = prepare_combat_profile(base, world, [rule])
    assert result["targets"] == [
        original,
        dict(scene_class=52, server_id=3221, hp=42, requires_mission=81, experience=0),
    ]
    with pytest.raises(ValueError, match="encounter"):
        prepare_combat_profile(
            base,
            world.model_copy(update={"encounters": encounters.EncounterPlan(**(PLAN | {"actors": {"81": 42}}))}),
            [rule],
        )
    assert base["targets"] == [original]
    with pytest.raises(ValueError):
        offer_action(Goal(kind="combat_encounter", pay="elite", ids=[81], counts=[2]), offer)


def test_encounter_checks_return_path(monkeypatch):
    """Reject an isolated actor even if both endpoints are on valid terrain.

    Args:
        monkeypatch: Substitute a disconnected surface under a synthetic objective.
    """
    monkeypatch.setattr(encounters, "localized_rows", lambda *a, **k: {52: {"Type": "2", "SourceSceneClass": "13"}})
    monkeypatch.setattr(encounters, "mounted_ground", lambda *a: ("test", object()))
    monkeypatch.setattr(encounters, "grounded_objective", lambda key, city, entry, ground: entry)
    monkeypatch.setattr(encounters, "checked_trip", lambda *a: {"status": "return_unverified"})
    plan = encounters.EncounterPlan(**PLAN)
    with pytest.raises(ValueError, match="return_unverified"):
        plan.layout(None, 81, contacts())
    monkeypatch.setattr(encounters, "checked_trip", lambda *a: {"status": "round_trip"})
    assert plan.layout(None, 81, contacts()) == dict(
        class_id=52,
        source_scene=13,
        move_speed=4,
        story_entry=[3, 8, 2],
        actors=[{"server_id": 3221, "target_mission_id": 81}],
    )
