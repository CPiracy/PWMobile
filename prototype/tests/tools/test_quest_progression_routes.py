"""Verify rank route metadata and structural role-level capacity without granting progression."""

import pytest
from quest_progression_routes import compile_rank_report, level_capacity, level_requirement, review_limit

from pwm.config.mission_rank_routes import RankRoutePolicy, prepare_rank_routes, rank_requirements_met
from pwm.game.global_game import MAX_STAT


def contact(npc=52, fly=0):
    """An exact stationary acceptance, target and report point."""
    row = {}
    for prefix, suffix in (("Acept", ""), ("Tar", "0"), ("Comit", "")):
        row.update(
            {
                f"{prefix}{field}{suffix}": str(value)
                for field, value in {
                    "NpcSceneID": 6,
                    "NpcDataID": npc,
                    "PosX": 10,
                    "PosY": 20,
                    "PosZ": 30,
                }.items()
            }
        )
        row[f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"] = str(fly)
    return row


@pytest.fixture
def rank_evidence():
    """One direct numeric rank milestone, distinct from its role-level gate."""
    return dict(
        policy=RankRoutePolicy(direct_npc_reports=True),
        bindings={
            20: {
                "status": "ready",
                "source": "predecessor_limit",
                "rank_id": 7,
                "camp": 0,
                "min_level": 71,
                "min_role_level": 50,
                "parent": 10,
                "eligible_ranks": [
                    {"rank_id": 7, "camp": 0, "min_level": 71},
                    {"rank_id": 9, "camp": 0, "min_level": 81},
                ],
            }
        },
        catalog={10: (False, {"NextMisID0": 20}, (1, 17)), 20: (False, {}, (1, 13))},
        rows={
            20: {
                "AutoAccept": "0",
                "AutoComit": "0",
                "AutoAcceptTrigerType": "1",
                "LogicID0": "999",
                "LogicID1": "-1",
                "LogicID2": "-1",
                "ScriptID": "-1",
                "EventTriggerID": "-1",
                "LimitID": "20",
                "BonusID": "30",
                "IsCanAbandon": "0",
            }
        },
        placements={20: contact()},
        dialogue_members={20},
        dialogue_verified={20},
        ordinary_rejections={},
        admissions={
            20: {"verified": True, "blocked": [], "min_level": 75, "any_of": [10], "all_of": [], "excluded": []}
        },
        configured={10},
    )


def test_rank_route_keeps_distinct_role_threshold_and_cultivation_fact(rank_evidence):
    """Prepare a reviewed route without claiming a role level establishes its rank."""
    row = prepare_rank_routes(**rank_evidence)[20]
    assert row["author_mode"] == "direct_npc_rank_report"
    assert row["parent"] == 10 and row["parent_configured"] is True
    assert row["required_role_level"] == 75
    assert row["binding"]["min_level"] == 71 and row["binding"]["camp"] == 0
    assert not row["runtime_ready"] and "cultivation_state_unavailable" in row["blocked"]
    assert rank_requirements_met(row, role_level=75, rank_id=7, camp=0, cultivation_level=71, turned_in={10})


@pytest.mark.parametrize(
    "updates",
    [
        dict(role_level=74),
        dict(rank_id=8),
        dict(camp=1),
        dict(cultivation_level=70),
        dict(turned_in={11}),
        dict(rank_id=None),
        dict(camp=None),
    ],
)
def test_rank_requirements_reject_unknown_or_other_lineage(rank_evidence, updates):
    """The future numeric requirement check must not replace a real rank with an ordinary level."""
    row = prepare_rank_routes(**rank_evidence)[20]
    facts = dict(role_level=75, rank_id=7, camp=0, cultivation_level=71, turned_in={10}) | updates
    assert not rank_requirements_met(row, **facts)


@pytest.mark.parametrize(
    "problem, reason",
    [
        ("branch", "unverified_direct_parent"),
        ("npc", "unverified_rank_report_shape"),
        ("flight", "flight_required"),
        ("dialogue", "unverified_rank_dialogue"),
        ("membership", "npc_membership_unverified"),
        ("actor", "dialogue_actor_condition"),
        ("admission", "admission_Camp"),
        ("parent", "pending_parent"),
        ("disabled", "unapproved_rank_report"),
    ],
)
def test_rank_route_does_not_remove_other_blockers(rank_evidence, problem, reason):
    """Never widen a rank route across its original actor, branch or admission conditions."""
    if problem == "branch":
        rank_evidence["catalog"][10] = (False, {"NextMisID0": 20, "NextMisID1": 21}, (1, 17))
    elif problem == "npc":
        rank_evidence["placements"][20]["ComitNpcDataID"] = "53"
    elif problem == "flight":
        rank_evidence["placements"][20] = contact(fly=1)
    elif problem == "dialogue":
        rank_evidence["dialogue_verified"] = set()
    elif problem == "membership":
        rank_evidence["dialogue_members"] = set()
    elif problem == "actor":
        rank_evidence["ordinary_rejections"] = {20: "dialogue_actor_condition"}
    elif problem == "admission":
        rank_evidence["admissions"][20]["blocked"] = ["Camp"]
    elif problem == "parent":
        rank_evidence["configured"] = set()
    else:
        rank_evidence["policy"] = RankRoutePolicy()
    row = prepare_rank_routes(**rank_evidence)[20]
    assert reason in row["blocked"] and not row["runtime_ready"]


def starting_stats(hp=10):
    """Provide valid initialized stats for a synthetic character model."""
    return {"max_hp": hp, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}


def test_level_capacity_reports_real_table_gaps_without_awarding_xp():
    """Track each creation model through exact configured automatic transitions."""
    progression = {
        "automatic": {
            "max_auto_level": 4,
            "server_level": 4,
            "levels": {
                "1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}, "2": {}}},
                "2": {"exp_required": 9, "stat_increases_by_profession": {"1": {}}},
                "3": {"exp_required": 11, "stat_increases_by_profession": {"1": {}}},
            },
        }
    }
    capacity = level_capacity(
        progression, None, {"1:0": starting_stats(), "2:0": starting_stats()}, {(1, 0), (2, 0)}, {}
    )
    assert capacity["models"]["1:0"]["maximum"] == 4
    assert capacity["models"]["2:0"]["maximum"] == 2
    assert level_requirement(4, capacity)["possible_models"] == ["1:0"]
    assert level_requirement(5, capacity)["reason"] == "level_unreachable"
    assert level_requirement(4, capacity)["reason"] == "xp_supply_unverified"


def test_manual_gate_does_not_imply_earned_advancement():
    """The manual gate is one conditional transition, not automatic progression beyond it."""
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 4,
            "levels": {
                "1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}},
            },
        },
        "2": {"exp_required": 9, "stat_increases": {}},
        "3": {"exp_required": 11, "stat_increases": {}},
    }
    gate = {
        "max_auto_level": 2,
        "server_level": 4,
        "season_prepare_start_level": 4,
        "unlock_time": 1,
        "required_mission": 20,
    }
    capacity = level_capacity(progression, gate, {"1:0": starting_stats()}, {(1, 0)}, {20: object()})
    assert capacity["models"]["1:0"]["maximum"] == 3
    assert capacity["models"]["1:0"]["unconditional_level"] == 2
    assert level_requirement(3, capacity)["reason"] == "manual_gate_unverified"
    assert level_requirement(4, capacity)["reason"] == "level_unreachable"


def test_stat_overflow_and_missing_starting_stats_are_not_capacity():
    """A numeric XP threshold alone cannot prove that the role can save the next level."""
    progression = {"1": {"exp_required": 7, "stat_increases": {"max_hp": 1}}}
    capacity = level_capacity(progression, None, {"1:0": starting_stats(MAX_STAT)}, {(1, 0), (2, 0)}, {})
    assert capacity["models"]["1:0"]["maximum"] == 1
    assert capacity["models"]["2:0"]["reason"] == "starting_stats_missing"


def test_limit_evidence_preserves_hidden_conditions_and_rejects_stale_check():
    """Do not erase a blocked camp or infer admission from the rank's display level."""
    embedded = {"m_Id": 20, "m_LimitID": 30, "m_BonusID": 40, "m_NextMisID": [-1]}
    mounted = {"LimitID": 30, "BonusID": 40}
    limit = {
        "m_Id": 30,
        "m_LowLevel": 75,
        "m_Camp": 0,
        "m_IsLoop": -1,
        "m_PreMisIDOr": [10],
        "m_PreMisIDAnd": [-1],
        "m_PreMisIDNot": [-1],
    }
    checks = {"limit_id": 30, "blocked": ["Camp"], "relation": "same_parents"}
    record = review_limit(embedded, mounted, limit, {}, checks)
    assert record["verified"] and record["min_level"] == 75 and record["camp"] == 0 and record["blocked"] == ["Camp"]
    assert not review_limit(embedded, mounted, limit, {}, checks | {"limit_id": 31})["verified"]


@pytest.mark.parametrize("condition, value", [("professions", [1]), ("excluded", [11]), ("any_of", [11])])
def test_rank_check_needs_all_authoritative_admission_facts(rank_evidence, condition, value):
    """Unknown profession, active exclusion, or contradictory lineage cannot authorize claims."""
    rank_evidence["admissions"][20][condition] = value
    row = prepare_rank_routes(**rank_evidence)[20]
    assert not rank_requirements_met(row, role_level=75, rank_id=7, camp=0, cultivation_level=71, turned_in={10, 11})


def test_rank_check_needs_a_configured_parent(rank_evidence):
    """The active server must recognize the earned predecessor for the future claim."""
    rank_evidence["configured"] = set()
    row = prepare_rank_routes(**rank_evidence)[20]
    assert not rank_requirements_met(row, role_level=75, rank_id=7, camp=0, cultivation_level=71, turned_in={10})


def test_client_only_rank_mission_cannot_get_author_route(rank_evidence):
    """A client-only record never authorizes a server-side report."""
    rank_evidence["catalog"][20] = (True, {}, (1, 13))
    row = prepare_rank_routes(**rank_evidence)[20]
    assert row["author_mode"] is None and not row["runtime_ready"]


def test_limit_review_cannot_hide_active_source_blocker():
    """Even a matching level and predecessor audit cannot erase a newly observed condition."""
    embedded = {"m_Id": 20, "m_LimitID": 30, "m_BonusID": 40, "m_NextMisID": [-1]}
    mounted = {"LimitID": 30, "BonusID": 40}
    limit = {
        "m_Id": 30,
        "m_LowLevel": 75,
        "m_Camp": 0,
        "m_IsLoop": -1,
        "m_PreMisIDOr": [10],
        "m_PreMisIDAnd": [-1],
        "m_PreMisIDNot": [-1],
    }
    checks = {"limit_id": 30, "blocked": [], "relation": "same_parents", "access": {"min_level": 75, "any_of": [10]}}
    assert review_limit(embedded, mounted, limit, {}, checks) == {
        "verified": False,
        "blocked": ["limit_review_mismatch", "Camp"],
    }


def test_release_rank_report_preserves_source_admission_and_exact_trial(rank_evidence):
    """Produce one server executable profile only from a proved earned rank and checked contact."""
    rank_evidence["bindings"][20].update(
        rank_id=7, camp=-1, min_level=11, min_role_level=1, eligible_ranks=[{"rank_id": 7, "camp": -1, "min_level": 11}]
    )
    rank_evidence["admissions"][20]["min_level"] = 1
    route = prepare_rank_routes(**rank_evidence)[20]
    import struct

    from pwm.config.mission_rules import FallbackReward
    from pwm.game.global_game import Scene, SceneNpc
    from pwm.game.global_missions import parse_mission
    from pwm.game.navigation import PoleGrid

    point = (0.25, 2.5, 0.25)
    for contact in route["contacts"].values():
        contact["position"] = list(point)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
    scene = Scene(6, point, ground=ground, require_ground_contact=True, npcs=(SceneNpc(1, 52, point, 1, 0),))
    trial = {"mission_id": 10, "rank_id": 7, "camp": -1, "milestone_level": 11}
    capacity = {"models": {"1:0": {"maximum": 1, "unconditional_level": 1, "reason": "transition_missing"}}}
    reward = FallbackReward(experience=0, silver=17)
    profile, blocked = compile_rank_report(20, route, trial, 1.0, {6: scene}, capacity, reward)
    assert not blocked and profile["action"] == {"reach_cultivation": 11, "cultivation_trial_id": 10}
    assert profile["access"] == {"min_level": 1, "any_of": [10]}
    assert profile["prerequisite_id"] == 10 and profile["silver"] == 17
    assert parse_mission(profile, None).reach_cultivation == 11
    for wrong in (dict(trial, rank_id=8), dict(trial, camp=1), dict(trial, milestone_level=10), None):
        profile, blocked = compile_rank_report(20, route, wrong, 1.0, {6: scene}, capacity, reward)
        assert profile is None and "cultivation_state_unavailable" in blocked


def test_release_does_not_open_report_for_unreachable_trial_model(rank_evidence):
    """The report cannot become ready for a model excluded from its earned trial."""
    rank_evidence["bindings"][20].update(
        rank_id=7, camp=-1, min_level=11, min_role_level=1, eligible_ranks=[{"rank_id": 7, "camp": -1, "min_level": 11}]
    )
    rank_evidence["admissions"][20]["min_level"] = 1
    route = prepare_rank_routes(**rank_evidence)[20]
    from pwm.config.mission_rules import FallbackReward

    trial = {
        "mission_id": 10,
        "rank_id": 7,
        "camp": -1,
        "milestone_level": 11,
        "trial_min_role_level": 3,
        "trial_professions": [1],
    }
    capacity = {"models": {"2:0": {"maximum": 2, "unconditional_level": 2, "reason": "transition_missing"}}}
    profile, blocked = compile_rank_report(20, route, trial, 1, {}, capacity, FallbackReward(experience=0, silver=17))
    assert profile is None
    assert {"rank_trial_profession_unreachable", "level_unreachable"} <= blocked
