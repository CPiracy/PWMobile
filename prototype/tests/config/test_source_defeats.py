"""Verify source-position personal defeats without broadening the existing offset mode."""

import pytest
from pydantic import ValidationError
from test_open_defeats import GIVER, MISSION, POLICY, SCENE, TARGET, fixture

from pwm.config.mission_rules import Defeat, SourceSpawn, spawn_defeat_targets
from pwm.config.open_defeats import defeat_catalog


def source_points():
    """Return two distinct source placements and a real checked approach sequence."""
    return [
        {
            "server_id": 35000000,
            "source_placement_id": 201,
            "scene_class": SCENE,
            "npc_data_id": TARGET,
            "position": [4.25, 2.5, 4.25],
            "approach": [[4.25, 2.5, 4.25]],
        },
        {
            "server_id": 35000001,
            "source_placement_id": 202,
            "scene_class": SCENE,
            "npc_data_id": TARGET,
            "position": [6.25, 2.5, 4.25],
            "approach": [[6.25, 2.5, 4.25]],
        },
    ]


def authored_defeat(**changes):
    """Return an explicitly reviewed two-target open defeat profile."""
    return {
        "count": 2,
        "per_defeat": 1,
        "spawn": source_points(),
        "open_defeat_type": [4, 2],
        "open_defeat_hp": 8,
        "source_return": [[1.25, 2.5, 1.25]],
        **changes,
    }


@pytest.mark.parametrize("problem", ["mixed", "duplicate_source", "duplicate_position", "missing_return", "not_open"])
def test_source_shape_requires_one_complete_open_defeat(problem):
    """Keep absolute source positions separate from all legacy anchored offsets."""
    data = authored_defeat()
    if problem == "mixed":
        data["spawn"][1] = {"server_id": 35000001, "offset": [1, 1]}
    elif problem == "duplicate_source":
        data["spawn"][1]["source_placement_id"] = 201
    elif problem == "duplicate_position":
        data["spawn"][1]["position"] = data["spawn"][0]["position"]
    elif problem == "missing_return":
        del data["source_return"]
    elif problem == "not_open":
        del data["open_defeat_type"]
        del data["open_defeat_hp"]
    with pytest.raises(ValidationError):
        Defeat.model_validate(data)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "wrong_actor",
        "wrong_scene",
        "wrong_contact",
        "missing_target_point",
        "off_surface",
        "invalid_approach",
        "invalid_return",
    ],
)
def test_source_spawn_revalidates_current_scene_target_and_complete_route(tmp_path, problem):
    """A source receipt does not bypass the actual target identity or grounded movement."""
    scene = fixture(tmp_path)
    catalog = defeat_catalog(tmp_path, {MISSION})
    target = catalog[2][MISSION]
    attrs = catalog[3][TARGET]
    data = authored_defeat()
    contact = {"data_id": GIVER, "position": list(scene.spawn), "radius": 2}
    if problem == "wrong_actor":
        data["spawn"][1]["npc_data_id"] = GIVER
    elif problem == "wrong_scene":
        data["spawn"][1]["scene_class"] = SCENE + 1
    elif problem == "wrong_contact":
        contact["data_id"] = TARGET
    elif problem == "missing_target_point":
        target.update({f"TarPos{axis}0": "-1" for axis in "XYZ"})
    elif problem == "off_surface":
        data["spawn"][1]["position"][1] = 90
    elif problem == "invalid_approach":
        data["spawn"][1]["approach"] = []
    elif problem == "invalid_return":
        data["source_return"] = []
    loot = Defeat.model_validate(data)
    assert isinstance(loot.spawn[0], SourceSpawn)
    if problem:
        with pytest.raises(ValueError):
            spawn_defeat_targets(MISSION, scene, target, TARGET, attrs, loot, giver=contact, recipient=contact)
        assert all(actor.data_id != TARGET for actor in scene.npcs)
    else:
        updated = spawn_defeat_targets(MISSION, scene, target, TARGET, attrs, loot, giver=contact, recipient=contact)
        assert {actor.position for actor in updated.npcs if actor.data_id == TARGET} == {
            (4.25, 2.5, 4.25),
            (6.25, 2.5, 4.25),
        }


def current_sources(root):
    """Produce the synthetic current numeric sources independently of source positions."""
    from pwm.config.mission_catalog import localized_rows, read_mission_contacts

    catalog = defeat_catalog(root, {MISSION})
    detail = (
        catalog[1][MISSION] | catalog[2][MISSION] | read_mission_contacts(root, {MISSION})[MISSION] | {"LogicID0": "2"}
    )
    contacts = localized_rows(root, "NpcAttr", {GIVER}, ("Level", "ForceId", "DialogRadius"))
    return catalog, detail, contacts


def reviewed_fixture(detail, graph):
    """Provide independent source fingerprints for one exact target."""
    from audit_mission_targets import placement_snapshot, point_fields, reference_snapshot

    from pwm.config.open_defeats import CONDITIONS

    actor_rows = {TARGET: {"ForceId": "2", "Level": "3"}}
    scenes = {SCENE: {"Type": "1", "CopySceneID": "0"}}
    mounted = {"LogicID0": 2, "LogicType": 2, "MisType": 4, "LimitID": 1}
    positions = [
        {"placement_id": item["source_placement_id"], "position": item["position"], "ground": "on_surface"}
        for item in source_points()
    ]
    review = {
        "missions": {
            MISSION: {
                "mission_id": MISSION,
                "type_pair": [4, 2],
                "reference_agreement": "exact",
                "population": "displayed_quota_grounded",
                "quantity": {"agreement": "exact", "display_counts": [2], "authored_counts": [2]},
                "base_reference": {"comparison": "exact", "snapshot_sha256": reference_snapshot([mounted, graph[1]])},
                "controls": {name: int(detail[name]) for name in CONDITIONS},
                "contacts": {"giver": point_fields(detail, "Acept"), "recipient": point_fields(detail, "Comit")},
                "source_table": "MisKillMonster",
                "slots": [
                    {
                        "index": 0,
                        "logic_id": 2,
                        "typed_npc_id": TARGET,
                        "candidate_scene": SCENE,
                        "actor_comparison": "exact",
                        "actor_kind": "ordinary_neutral",
                        "mounted_target": point_fields(detail, "Tar", "0"),
                    }
                ],
            }
        },
        "actors": {TARGET: {"comparison": "exact", "snapshot_sha256": reference_snapshot(actor_rows[TARGET])}},
        "scenes": {SCENE: {"comparison": "exact", "snapshot_sha256": reference_snapshot(scenes[SCENE])}},
        "placements": {
            TARGET: {
                SCENE: {"positions": positions, "source_snapshot_sha256": placement_snapshot(TARGET, SCENE, positions)}
            }
        },
    }
    return review, mounted, actor_rows, scenes


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        (None, None),
        ("base", "source_base_changed"),
        ("controls", "source_controls_changed"),
        ("contact", "source_contact_changed"),
        ("actor", "source_actors_changed"),
        ("scene", "source_scenes_changed"),
        ("target", "source_target_changed"),
        ("position", "source_target_position_changed"),
        ("placement", "source_placements_changed"),
        ("count", "source_target_or_count_unverified"),
    ],
)
def test_source_review_rechecks_current_references_before_any_position_is_used(tmp_path, problem, reason):
    """A stale or altered evidence record never grants source placement admission."""
    import json

    from quest_source_spawns import reviewed_positions

    fixture(tmp_path)
    catalog, detail, _ = current_sources(tmp_path)
    graph = catalog[0][MISSION]
    review, mounted, actors, scenes = reviewed_fixture(detail, graph)
    count = [2]
    if problem == "base":
        mounted["LimitID"] = 2
    elif problem == "controls":
        detail["AutoComit"] = "1"
    elif problem == "contact":
        detail["ComitPosX"] = "3"
    elif problem == "actor":
        actors[TARGET]["Level"] = "4"
    elif problem == "scene":
        scenes[SCENE]["Type"] = "2"
    elif problem == "target":
        detail["TarNpcDataID0"] = str(GIVER)
    elif problem == "position":
        detail["TarPosX0"] = "6"
    elif problem == "placement":
        review["placements"][TARGET][SCENE]["positions"][0]["position"][0] = 100
    elif problem == "count":
        count = [3]
    rows, error = reviewed_positions(
        json.loads(json.dumps(review)), MISSION, detail, count, mounted, graph, actors, scenes
    )
    assert error == reason
    if reason is None:
        assert [row["source_placement_id"] for row in rows] == [201, 202]
    else:
        assert rows is None


def test_source_route_fallback_round_trips_rule_and_current_personal_targets(tmp_path, monkeypatch):
    """Source witness is accepted only via the ordinary open defeat policy and runtime loader."""
    from compile_quest_balance import Goal, offer_action
    from compile_quest_batches import infer_offer
    from prepare_quest_world import open_defeat_combat_targets
    from quest_source_spawns import plan_source_route

    from pwm.config import open_defeats
    from pwm.config.mission_rules import Rule, load_continuations
    from pwm.config.open_defeats import OpenDefeatPolicy
    from pwm.game.global_missions import parse_missions

    scene = fixture(tmp_path)
    catalog, detail, actors = current_sources(tmp_path)
    positions = [
        {field: value for field, value in item.items() if field not in ("server_id", "approach")}
        for item in source_points()
    ]
    policy = OpenDefeatPolicy.model_validate(POLICY)

    def planner(key, current_scene, report, settings):
        """Pass reviewed source points through the standard bounded walking planner."""
        return plan_source_route(
            key, current_scene, detail, actors, catalog[3][TARGET], positions, report["counts"][0], settings
        )

    requests = {MISSION: ("defeat", [2])}
    legacy = open_defeats.plan_open_defeats(catalog, {SCENE: scene}, requests, policy, source_planner=planner)[MISSION]
    assert "placement_source" not in legacy
    assert all("offset" in spawn for spawn in legacy["offer"]["defeat_spawn"])
    monkeypatch.setattr(open_defeats, "candidate_spawns", lambda *args, **kwargs: None)
    report = open_defeats.plan_open_defeats(catalog, {SCENE: scene}, requests, policy, source_planner=planner)[MISSION]
    assert report["reason"] == "ready" and report["placement_source"] == "audited_scene_npc"
    assert {row["source_placement_id"] for row in report["offer"]["defeat_spawn"]} == {201, 202}
    assert report["offer"]["source_return"]
    goal = Goal(kind="defeat", pay="hunt", ids=[MISSION], counts=[2])
    offer = infer_offer(goal, (4, 2), detail, independent=False, conditions=report["offer"])
    action = offer_action(goal, offer)
    rule = Rule(mission_id=MISSION, limit_id=1, logic_id=2, action=action, correct_contact_height="both")
    parent = {
        "mission_id": 12,
        "scene_class": SCENE,
        "npc": None,
        "start_professions": [1],
        "turn_in_npc": {"data_id": GIVER, "position": list(scene.spawn), "radius": 2},
        "action": {"complete_on_accept": True},
    }
    scenes = {SCENE: scene}
    additions = load_continuations(
        tmp_path, {MISSION: rule}, {str(MISSION): {"experience": 1, "silver": 1}}, [parent], scenes
    )
    mission = parse_missions([parent, *additions])[MISSION]
    assert mission.loot.personal_targets and mission.loot.count == 2
    targets = open_defeat_combat_targets(tmp_path, [rule])
    assert all(target["requires_mission"] == MISSION and target["experience"] == 0 for target in targets)
    assert {actor.position for actor in scenes[SCENE].npcs if actor.data_id == TARGET} == {
        (4.25, 2.5, 4.25),
        (6.25, 2.5, 4.25),
    }


def test_source_planner_cannot_approve_an_unknown_event(tmp_path):
    """An alternate position pool cannot change the prior event policy checks."""
    from pwm.config.open_defeats import OpenDefeatPolicy, plan_open_defeats

    scene = fixture(tmp_path, "event")

    def unexpected(*args):
        """Fail if the invalid event gets as far as source route planning."""
        pytest.fail("Unapproved event reached source planner")

    result = plan_open_defeats(
        defeat_catalog(tmp_path, {MISSION}),
        {SCENE: scene},
        {MISSION: ("defeat", [2])},
        OpenDefeatPolicy.model_validate(POLICY),
        source_planner=unexpected,
    )[MISSION]
    assert result["reason"] == "script_or_secondary_action"
