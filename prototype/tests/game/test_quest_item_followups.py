"""Verify authored item follow-ups before loading the mounted world."""

import tomllib
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import attach_quest_item_followups as author
import pytest

from pwm.game.global_game import SceneNpc


@pytest.fixture
def author_world(monkeypatch):
    """Provide one grounded town with distinct contacts and a gathering node."""
    giver = SceneNpc(200, 30, (0.0, 0.0, 0.0), 1, 1)
    recipient = SceneNpc(201, 31, (4.0, 0.0, 0.0), 1, 1)
    scene = SimpleNamespace(
        class_id=11,
        npcs=(giver, recipient),
        spawn=giver.position,
        start_professions=(1,),
        supports_public_return=True,
        require_ground_contact=True,
        ground=SimpleNamespace(resolve_entry=lambda point, **kwargs: point),
        ground_profile=None,
        accepts_saved_position=lambda position, profile: True,
    )
    monkeypatch.setattr(author, "contact_point", lambda scene, origin, npc, radius: npc.position)
    monkeypatch.setattr(author, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    return {11: scene}


def quest(key, kind, **overrides):
    """Build one author rule with explicit reward and public contact."""
    return {"id": key, "kind": kind, "scene_class": 11, "giver": 200, "experience": 3, "silver": 5} | overrides


def policy(*quests):
    """Provide the operator's shared world settings and authored rules."""
    return {
        "mission_count": len(quests),
        "contact_radius": 0.8,
        "objective_radius": 0.6,
        "actor_base": 50_500_000,
        "opponent_hp": 40,
        "respawn_ms": 1500,
        "quests": list(quests),
    }


def test_author_followups_keep_live_operators_and_order(author_world):
    """Order external and local prerequisites and retain each operation's meaning."""
    gather_source = {
        "scene_class": 11,
        "pos_id": 46,
        "item_id": 500,
        "position": [8, 0, 0],
        "radius": 3,
    }
    entry = policy(
        quest(13, "pickup", prerequisite_id=12, creature=6003, item_id=601, count=3, ground_hint=[9, 0, 4]),
        quest(12, "inspect", prerequisite_id=11, position=[3, 0, 4], access={"professions": [1]}),
        quest(11, "deliver", prerequisite_id=10, recipient=201, item_id=602, count=1),
        quest(14, "gather", prerequisite_any_of=[11, 12], source_id=46, item_id=500, count=2),
    )
    rows, actors, targets = author.build_followups(entry, author_world, {10: 11}, {"source": gather_source})
    assert [row["mission_id"] for row in rows] == [11, 12, 13, 14]
    delivery, inspection, pickup, gather = (row["action"] for row in rows)
    assert delivery["item_operation"]["issue_at_accept"]
    assert delivery["item_operation"]["source_id"] == 31
    assert inspection["requires_interaction"]
    assert rows[1]["access"] == {"professions": [1]}
    assert pickup["item_operation"]["count"] == 3
    assert gather["item_operation"]["count_by"] == "operations"
    assert [actor.data_id for actor in actors[11]] == [6003]
    assert targets[0]["victory_drop"] == {"item_id": 601, "quantity": 1}
    assert rows[-1]["prerequisite_any_of"] == [11, 12]


@pytest.mark.parametrize("parent_scene", (None, 38))
def test_author_followups_reject_missing_or_unreachable_parent(author_world, parent_scene):
    """Catch missing or remote prerequisites before the playable pack is written."""
    entry = policy(quest(11, "deliver", prerequisite_id=10, recipient=201, item_id=602, count=1))
    prior = {} if parent_scene is None else {10: parent_scene}
    with pytest.raises(ValueError, match="prerequisite"):
        author.build_followups(entry, author_world, prior)


def test_author_followups_reject_ambiguous_drop_source(author_world):
    """Prevent unrelated objectives from counting the same world drop."""
    first = quest(11, "pickup", creature=6003, item_id=601, count=3, ground_hint=[9, 0, 4])
    second = first | {"id": 12, "ground_hint": [10, 0, 7]}
    with pytest.raises(ValueError, match="conflicting"):
        author.build_followups(policy(first, second), author_world, {})


def test_gather_budget_combines_action_and_item_counts():
    """Allow a realistic mix of gather counts within the mounted vigor balance."""
    operations = [
        SimpleNamespace(kind="gather", count=90, count_by="operations"),
        SimpleNamespace(kind="gather", count=30, count_by="items"),
        SimpleNamespace(kind="gather", count=1, count_by="operations"),
    ]
    craft = {"source": {"quantity": 10, "vigor": 10}, "starting_vigor": 940}
    author.verify_gather_budget(craft, operations)
    with pytest.raises(ValueError, match="budget"):
        author.verify_gather_budget(craft | {"starting_vigor": 939}, operations)


def test_followup_pack_accounts_for_every_previously_held_quest():
    """Keep authored decisions aligned with the previous review scope."""
    directory = Path(__file__).resolve().parents[2] / "config/acceptance"
    pack = tomllib.loads((directory / "quest-item-followup-pack.toml").read_text(encoding="utf-8"))
    review = tomllib.loads((directory / "quest-item-operation-review.toml").read_text(encoding="utf-8"))
    expected = {key for family in review["held"].values() for key in family}
    rules = pack["quests"]
    assert {rule["id"] for rule in rules} == expected
    assert len(rules) == pack["mission_count"] == len(expected)
    assert Counter(rule["kind"] for rule in rules) == {"pickup": 41, "deliver": 30, "inspect": 6, "gather": 2}
    assert all(rule["semantic"] and rule["experience"] > 0 and rule["silver"] > 0 for rule in rules)


def test_survey_pack_keeps_the_starter_inspection_links():
    """Keep distinct author sites and preserve the early profession branches."""
    directory = Path(__file__).resolve().parents[2] / "config/acceptance"
    pack = tomllib.loads((directory / "quest-survey-pack.toml").read_text(encoding="utf-8"))
    rules = {rule["id"]: rule for rule in pack["quests"]}
    assert len(rules) == len(pack["quests"]) == pack["mission_count"] == 78
    assert all(rule["kind"] == "inspect" and rule["semantic"] for rule in rules.values())
    assert len({(rule["scene_class"], *rule["position"]) for rule in rules.values()}) == len(rules)
    assert {
        key: (rule["prerequisite_id"], rule["access"]["professions"][0])
        for key, rule in rules.items()
        if "access" in rule
    } == {
        141: (140, 12),
        188: (187, 14),
        2001: (2000, 4),
        2005: (2004, 5),
        2009: (2008, 2),
        2013: (2012, 3),
        2017: (2016, 0),
        2052: (2051, 1),
        3111: (3110, 6),
        3115: (3114, 7),
        3119: (3118, 8),
    }
