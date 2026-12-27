"""Verify disjoint one-time experience budgets and admission-only projections."""

from dataclasses import replace

import pytest
from compile_quest_access import GatePolicy
from quest_profile_balance import compare_profiles, path_resources, profile_balance, target_histories
from quest_xp_budget import (
    admission_evidence,
    authored_projections,
    cohort,
    economy_report,
    level_costs,
    level_for_budget,
    live_progression_bound,
    objective_cohort,
    partition_missions,
    reward_evidence,
    runtime_gate,
    summarize,
)

from pwm.config.mission_access import MissionAccess
from pwm.config.quests import ItemOperationTarget
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import MissionClientAccept, MissionCopyScene, MissionProfile


@pytest.mark.parametrize(("job", "cap", "xp", "level"), [(0, 3, 35, 3), (0, 1, 23, 1), (1, 3, 0, 1)])
def test_one_profession_must_earn_levels_before_using_higher_quests(job, cap, xp, level):
    """Keep disconnected rewards and the other side of a choice out of one role's budget."""

    def mission(k, amount, parent=None, **extra):
        """Create a numeric quest with optional role and path restrictions."""
        return MissionProfile(1, k, None, None, None, amount, parent, **extra)

    missions = {
        1: mission(1, 3, start_professions=(0,), choice=(2, 3)),
        2: mission(2, 20, 1, choice_prerequisite=1),
        3: mission(3, 7, 1, choice_prerequisite=1),
        4: mission(4, 12, 3, access=MissionAccess(min_level=2)),
        5: mission(5, 13, 4, reach_level=3, prerequisite_any_of=()),
        6: mission(6, 999, 3, access=MissionAccess(all_of=(2,))),
        7: mission(7, 999, 1, transfer_profession=1),
        8: mission(8, 999, reach_level=4),
    }
    bound = live_progression_bound(missions, {1: 0, 2: 10, 3: 20, 4: 300}, job, cap)
    assert (bound["experience"], bound["level"]) == (xp, level)
    assert not {6, 7, 8}.intersection(bound["missions"])
    if job == 0:
        assert bound["missions"] == ([1, 3, 4, 5] if cap == 3 else [1, 2])


def test_budget_preserves_the_played_order_through_a_branch_fork():
    """Keep unlocks before lower-numbered children and never splice two alternatives."""
    missions = {
        40: MissionProfile(1, 40, None, None, None, 4, None),
        30: MissionProfile(1, 30, None, None, None, 6, 40, choice=(10, 20)),
        10: MissionProfile(1, 10, None, None, None, 20, 30, choice_prerequisite=30),
        20: MissionProfile(1, 20, None, None, None, 12, 30, choice_prerequisite=30),
        5: MissionProfile(1, 5, None, None, None, 15, 20, access=MissionAccess(min_level=3)),
    }
    bound = live_progression_bound(missions, {1: 0, 2: 10, 3: 22}, 0, 3, include_order=True, include_candidates=True)
    assert bound["ordered_turn_ins"] == [40, 30, 20, 5]
    assert bound["missions"] == [5, 20, 30, 40]
    assert bound["candidate_missions"] == [5, 10, 20, 30, 40]
    assert bound["experience"] == 37


def test_positive_history_allows_alternatives_and_never_uses_its_own_award():
    """Revisit earlier rows after a valid alternative but keep the first high-level reward unavailable."""
    missions = {
        5: MissionProfile(1, 5, None, None, None, 100, 4, access=MissionAccess(min_level=3)),
        4: MissionProfile(1, 4, None, None, None, 8, None, prerequisite_any_of=(2, 3)),
        3: MissionProfile(1, 3, None, None, None, 6, None, access=MissionAccess(any_of=(1, 2))),
        2: MissionProfile(1, 2, None, None, None, 900, None, start_professions=(1,)),
        1: MissionProfile(1, 1, None, None, None, 4, None),
    }
    bound = live_progression_bound(missions, {1: 0, 2: 10, 3: 20}, 0, 3)
    assert bound == {"missions": [1, 3, 4], "experience": 18, "level": 2}


def test_sibling_paths_share_only_the_settled_prefix(monkeypatch):
    """Evaluate the common root once and never borrow XP from the other branch."""
    root = MissionAccess()
    checked = []
    reasons = MissionAccess.reasons

    def counted(self, role, stages):
        if self is root:
            checked.append(role["level"])
        return reasons(self, role, stages)

    monkeypatch.setattr(MissionAccess, "reasons", counted)
    missions = {
        1: MissionProfile(1, 1, None, None, None, 4, None, access=root, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 5, 1, choice_prerequisite=1),
        3: MissionProfile(1, 3, None, None, None, 6, 1, choice_prerequisite=1),
        4: MissionProfile(1, 4, None, None, None, 20, 2, access=MissionAccess(min_level=2)),
        5: MissionProfile(1, 5, None, None, None, 12, 3, access=MissionAccess(min_level=2)),
    }
    bound = live_progression_bound(missions, {1: 0, 2: 10}, 0, 2, include_candidates=True)
    assert bound == {"experience": 22, "level": 2, "missions": [1, 3, 5], "candidate_missions": [1, 2, 3, 5]}
    assert checked == [1]


def test_large_terminal_choice_group_keeps_alternatives_without_pooling_payouts():
    """Use one payout per branch across a batch larger than the old enumeration cap."""
    missions = {}
    for key in range(1, 193, 3):
        missions[key] = MissionProfile(1, key, None, None, None, 1, None, choice=(key + 1, key + 2))
        missions[key + 1] = MissionProfile(1, key + 1, None, None, None, 2, key, choice_prerequisite=key)
        missions[key + 2] = MissionProfile(1, key + 2, None, None, None, 3, key, choice_prerequisite=key)

    result = live_progression_bound(missions, {1: 0}, 0, 1, include_candidates=True)

    assert result["experience"] == 256
    assert len(result["missions"]) == 128
    assert result["candidate_missions"] == list(range(1, 193))
    assert "search_limited" not in result


def test_ascension_threshold_is_not_interchangeable_with_an_ordinary_level():
    """Reject the larger terminal award until the next level is already funded."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 10, None, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 2, 1, choice_prerequisite=1, reach_level=2),
        3: MissionProfile(1, 3, None, None, None, 99, 1, choice_prerequisite=1, ready_for_ascension=2),
    }
    result = live_progression_bound(missions, {1: 0, 2: 10, 3: 20}, 0, 2, include_candidates=True)

    assert result == {"experience": 12, "level": 2, "missions": [1, 2], "candidate_missions": [1, 2]}


def test_independent_follow_ups_have_one_budget_and_preserve_every_witness():
    """Explore a linear number of independent groups, each with a paid follow-up."""
    missions = {}
    groups = range(1, 81, 4)
    for key in groups:
        missions[key] = MissionProfile(1, key, None, None, None, 1, None, choice=(key + 1, key + 2))
        missions[key + 1] = MissionProfile(1, key + 1, None, None, None, 1, key, choice_prerequisite=key)
        missions[key + 2] = MissionProfile(1, key + 2, None, None, None, 5, key, choice_prerequisite=key)
        missions[key + 3] = MissionProfile(1, key + 3, None, None, None, 8, key + 1)
    result = live_progression_bound(missions, {1: 0}, 0, 1, include_candidates=True, include_order=True)
    assert "search_limited" not in result
    assert result["experience"] == 10 * len(groups)
    assert result["candidate_missions"] == list(missions)
    assert set(result["missions"]) == set(missions) - {key + 2 for key in groups}
    history = result["ordered_turn_ins"]
    assert len(history) == len(set(history))
    assert all(history.index(key) < history.index(key + 1) < history.index(key + 3) for key in groups)


def test_unaffordable_menus_do_not_multiply_their_ordinary_successors():
    """Follow a linked ordinary route even when many optional menus require a later level."""
    missions = {}
    ordinary = []
    for key in range(1, 37, 3):
        missions[key] = MissionProfile(
            1, key, None, None, None, 1000, None, choice=(key + 1, key + 2), access=MissionAccess(min_level=2)
        )
        missions[key + 1] = MissionProfile(
            1,
            key + 1,
            None,
            None,
            None,
            1,
            None,
            choice_prerequisite=key,
            choice_alternative=True,
        )
        missions[key + 2] = MissionProfile(1, key + 2, None, None, None, 9, key, choice_prerequisite=key)
        ordinary.append(key + 1)
    missions[40] = MissionProfile(1, 40, None, None, None, 2, None, access=MissionAccess(all_of=tuple(ordinary)))
    ordinary.append(40)

    result = live_progression_bound(missions, {1: 0, 2: 100}, 0, 2, include_candidates=True)

    assert result == {"level": 1, "experience": 14, "missions": ordinary, "candidate_missions": ordinary}


def test_one_history_must_satisfy_both_menu_rewards_and_shared_access():
    """Preserve cross-menu requirements even when only one side uses an access list."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 0, None, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 5, 1, choice_prerequisite=1),
        3: MissionProfile(1, 3, None, None, None, 1, 1, choice_prerequisite=1),
        4: MissionProfile(1, 4, None, None, None, 0, None, choice=(5, 6)),
        5: MissionProfile(1, 5, None, None, None, 5, 4, choice_prerequisite=4),
        6: MissionProfile(1, 6, None, None, None, 1, 4, choice_prerequisite=4),
        7: MissionProfile(1, 7, None, None, None, 40, 3, access=MissionAccess(any_of=(6,))),
        8: MissionProfile(1, 8, None, None, None, 60, 2, access=MissionAccess(all_of=(3, 5))),
    }
    result = live_progression_bound(missions, {1: 0}, 0, 1, include_candidates=True)
    assert result["missions"] == [1, 3, 4, 6, 7]
    assert result["experience"] == 42
    assert result["candidate_missions"] == list(range(1, 8))


def test_a_choice_keeps_a_higher_level_alternative_open_until_other_experience_is_earned():
    """Let another independent branch supply XP before choosing the later reward."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 0, None, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 6, 1, choice_prerequisite=1),
        3: MissionProfile(1, 3, None, None, None, 25, 1, choice_prerequisite=1, access=MissionAccess(min_level=2)),
        4: MissionProfile(1, 4, None, None, None, 0, None, choice=(5, 6)),
        5: MissionProfile(1, 5, None, None, None, 10, 4, choice_prerequisite=4),
        6: MissionProfile(1, 6, None, None, None, 2, 4, choice_prerequisite=4),
        7: MissionProfile(1, 7, None, None, None, 1, 6),
    }

    result = live_progression_bound(missions, {1: 0, 2: 10}, 0, 2, include_candidates=True)

    assert result == {"experience": 35, "level": 2, "missions": [1, 3, 4, 5], "candidate_missions": list(missions)}


@pytest.fixture
def alternative_choice_missions():
    """Provide a legacy chain and three distinct possible continuations."""
    return {
        1: MissionProfile(1, 1, None, None, None, 1, None),
        2: MissionProfile(1, 2, None, None, None, 10, 1, choice=(3, 4), start_professions=(1,)),
        3: MissionProfile(1, 3, None, None, None, 4, 1, choice_prerequisite=2, choice_alternative=True),
        4: MissionProfile(1, 4, None, None, None, 6, 3, choice_prerequisite=2, choice_alternative=True),
        5: MissionProfile(1, 5, None, None, None, 3, 3, access=MissionAccess(all_of=(2,))),
        6: MissionProfile(1, 6, None, None, None, 8, 4, access=MissionAccess(all_of=(2,))),
        7: MissionProfile(1, 7, None, None, None, 9, 4, access=MissionAccess(all_of=(3,))),
    }


@pytest.mark.parametrize(
    ("profession", "menu_level", "best", "experience", "candidates"),
    [
        (1, 1, [1, 2, 4, 6], 25, [1, 2, 3, 4, 5, 6, 7]),
        (1, 2, [1, 3, 4, 7], 20, [1, 3, 4, 7]),
        (2, 1, [1, 3, 4, 7], 20, [1, 3, 4, 7]),
    ],
)
def test_xp_budget_keeps_legacy_and_both_alternative_choice_paths(
    alternative_choice_missions, profession, menu_level, best, experience, candidates
):
    """Keep separate XP histories when the new choice is open, unaffordable or unavailable."""
    missions = alternative_choice_missions
    missions[2] = replace(missions[2], access=MissionAccess(min_level=menu_level))
    result = live_progression_bound(missions, {1: 0, 2: 5}, profession, 2, include_candidates=True)
    assert (result["missions"], result["experience"], result["candidate_missions"]) == (best, experience, candidates)


def test_profile_history_retains_legacy_chain_before_optional_choice(alternative_choice_missions):
    """Keep both old siblings reachable in order for a role unable to start the new choice."""
    levels = {"2:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    rows = target_histories(alternative_choice_missions, levels, (3, 4, 7))["models"]["2:0"]
    assert rows[3]["turn_ins"] == [1, 3]
    assert rows[4]["turn_ins"] == [1, 3, 4]
    assert rows[7]["turn_ins"] == [1, 3, 4, 7]


def test_partial_choice_search_does_not_report_unvisited_paths_as_lost(monkeypatch):
    """Expose remaining search work without claiming the profile lost quests or XP."""
    monkeypatch.setattr("quest_xp_budget.MAX_QUEST_BRANCH_STATES", 1)
    missions = {
        1: MissionProfile(1, 1, None, None, None, 0, None, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 2, 1, choice_prerequisite=1),
        3: MissionProfile(1, 3, None, None, None, 4, 1, choice_prerequisite=1),
        4: MissionProfile(1, 4, None, None, None, 1, 2),
    }
    partial = live_progression_bound(missions, {1: 0}, 0, 1, include_candidates=True)
    complete = {"experience": 4, "missions": [1, 3], "level": 1, "candidate_missions": list(missions)}
    before = {"mission_ids": list(missions), "models": {"0:0": {"quest_xp_bound": complete}}}
    after = {"mission_ids": list(missions), "models": {"0:0": {"quest_xp_bound": partial}}}

    assert partial["search_limited"]
    assert partial["candidate_missions"] == [1]
    assert compare_profiles(before, after)["models"]["0:0"]["lost_candidates"] is None
    assert compare_profiles(before, after)["models"]["0:0"]["experience_delta"] is None


@pytest.mark.parametrize(
    ("gate", "admission"),
    [("client_accept", MissionClientAccept(1, 2, 0)), ("copy_scene", MissionCopyScene(4, 2, 0, ()))],
)
@pytest.mark.parametrize("starter_xp", [9, 10])
def test_quest_requires_the_client_or_instance_level_before_reward(gate, admission, starter_xp):
    """The objective's own payout cannot pay for admission to that objective."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, starter_xp, None),
        2: MissionProfile(1, 2, None, None, None, 100, 1, **{gate: admission}),
    }
    result = live_progression_bound(missions, {1: 0, 2: 10, 3: 50}, 0, 3)
    assert result["missions"] == ([1, 2] if starter_xp == 10 else [1])
    assert result["experience"] == (110 if starter_xp == 10 else 9)


def test_profile_comparison_keeps_both_choice_paths_and_uses_authored_progression():
    """Detect a lost path even when another choice still gives the highest XP."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 4, None, choice=(2, 3)),
        2: MissionProfile(1, 2, None, None, None, 20, 1, choice_prerequisite=1),
        3: MissionProfile(1, 3, None, None, None, 5, 1, choice_prerequisite=1),
        4: MissionProfile(1, 4, None, None, None, 1, 3, access=MissionAccess(min_level=2)),
    }
    stats = {"max_hp": 10, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
    settings = {
        "progression": {"1": {"exp_required": 9, "stat_increases": {}}},
        "starting_stats": {"1:0": stats},
        "creation_models": {(1, 0), (1, 1)},
    }
    before = profile_balance(missions, settings)
    updated = missions | {3: MissionProfile(1, 3, None, None, None, 4, 1, choice_prerequisite=1)}
    after = profile_balance(updated, settings)
    bound = before["models"]["1:0"]["quest_xp_bound"]
    assert bound == {"missions": [1, 2], "experience": 24, "level": 2, "candidate_missions": [1, 2, 3, 4]}
    assert before["models"]["1:1"]["quest_xp_bound"] is None
    result = compare_profiles(before, after)
    assert result["models"]["1:0"]["lost_candidates"] == [4]
    assert result["models"]["1:0"]["experience_delta"] == 0
    assert result["models"]["1:1"]["experience_delta"] is None
    initial_history = target_histories(missions, before["models"], (4,))["models"]["1:0"][4]
    revised_history = target_histories(updated, after["models"], (4,))["models"]["1:0"][4]
    assert initial_history["first_unfunded_level"] is None
    assert revised_history["first_unfunded_level"] == {"mission_id": 4, "level": 2, "required_xp": 9, "preceding_xp": 8}


def test_mounted_witness_requires_independent_alternatives_and_exclusive_choice():
    """Two independent prerequisite groups must both be fulfilled by the same role."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 0, None, start_professions=(1,)),
        2: MissionProfile(1, 2, None, None, None, 0, None, start_professions=(2,)),
        3: MissionProfile(2, 3, None, None, None, 0, 1),
        4: MissionProfile(2, 4, None, None, None, 0, 1),
        5: MissionProfile(
            2,
            5,
            None,
            None,
            None,
            0,
            None,
            prerequisite_any_of=(1, 2),
            access=MissionAccess(any_of=(3, 4), excluded=(4,)),
            client_accept=MissionClientAccept(15, 1, 1),
        ),
        10: MissionProfile(1, 10, None, None, None, 0, 1, choice=(11, 12)),
        11: MissionProfile(1, 11, None, None, None, 0, 10, choice_prerequisite=10),
        12: MissionProfile(1, 12, None, None, None, 0, 10, choice_prerequisite=10),
        13: MissionProfile(1, 13, None, None, None, 0, 10, access=MissionAccess(all_of=(11, 12))),
    }
    levels = {"1:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    rows = target_histories(missions, levels, (5, 13, 99))["models"]["1:0"]
    assert rows[5]["turn_ins"] == [1, 3, 5]
    assert rows[5]["scene_classes"] == [1, 2, 2]
    assert rows[5]["client_accepts"] == {5: 15}
    assert rows[13]["reason"] == "cycle_or_exclusion"
    conflicts = rows[13]["order_conflicts"]
    assert {"at_mission": 11, "required": 12, "why": "excluded"} in conflicts
    assert {"at_mission": 12, "required": 11, "why": "excluded"} in conflicts
    assert "order_conflicts" not in rows[5]
    assert rows[99]["reason"] == "not_configured"


def test_path_resources_prices_entry_before_payout_and_counts_fixed_grants_once():
    """An exchange payout cannot fund its own payment and a carried item occupies slots."""
    bag = parse_bag({"slots": 4, "items": {str(key): {"max_stack": 1, "bound": False} for key in (17, 31, 32)}})
    carry = ItemOperationTarget(kind="deliver", item_id=17, count=2, source_id=1, issue_at_accept=True)
    exchange = ItemOperationTarget(
        kind="exchange",
        item_id=32,
        count=1,
        source_id=1,
        payment={"item_id": 31, "quantity": 2},
        entry_fee_silver=7,
    )
    gather = ItemOperationTarget(kind="gather", item_id=32, count=3, source_id=2, count_by="operations")
    path = [
        MissionProfile(1, 1, None, None, None, 2, None, item_operation=carry, silver=5),
        MissionProfile(1, 2, None, None, None, 3, 1, item_operation=exchange, silver=9, items=((31, 2),)),
        MissionProfile(1, 3, None, None, None, 0, 2, item_operation=gather),
    ]
    budget = path_resources(path, 1, bag)
    assert budget["required_silver"] == 2
    assert budget["silver"] == 7 and budget["experience"] == 5
    assert budget["required_items"] == {}
    assert budget["items"] == {31: 2, 32: 1}
    assert budget["backpack"] == {"slots": 4, "minimum_peak_slots_if_retained": 3}
    assert budget["unpriced_actions"] == {3: "gather"}


def test_path_resources_marks_the_airbus_receipt_as_external():
    """Keep the configured reward while reporting the unverified travel prerequisite."""
    report = MissionProfile(1, 386, None, None, None, 2, None, airbus_prerequisite=4)
    budget = path_resources([report], 1, None)
    assert budget["experience"] == 2
    assert budget["unpriced_actions"] == {386: "airbus_requires_terminal_receipt"}


def test_catalog_curve_exact_boundaries():
    """Use the current-level cost once, retaining the remainder at the ceiling."""
    levels = {key: {"m_Id": key, "m_ExpNeed": cost} for key, cost in enumerate((41, 105, 184, 281), 1)}
    curve = level_costs(levels)
    assert curve == {1: 0, 2: 41, 3: 146, 4: 330}
    assert level_for_budget(329, curve) == {"level": 3, "remainder": 183, "catalog_ceiling": False}
    assert level_for_budget(330, curve) == {"level": 4, "remainder": 0, "catalog_ceiling": True}
    assert level_for_budget(611, curve) == {"level": 4, "remainder": 281, "catalog_ceiling": True}
    del levels[2]
    with pytest.raises(ValueError):
        level_costs(levels)


def test_partition_does_not_double_count_live_overlap():
    """The active baseline and outside live scope are disjoint, with complete draft diagnostics."""
    groups = partition_missions(
        {1, 2, 3, 4}, {1, 5}, {"2": {"offer": {"safe": True}}, "3": {"offer": None}, "4": {"offer": {}}}
    )
    assert groups == {
        "baseline_active": {1},
        "baseline_draft": {2},
        "baseline_other": {3, 4},
        "live_outside_baseline": {5},
    }
    with pytest.raises(ValueError):
        partition_missions({1, 2}, {1}, {"1": {"offer": None}})


def test_authored_awards_and_raw_rewards_are_separate_metrics():
    """An active quest's exact configured payout supersedes its plan in the union budget."""
    plan, live = {1: 5, 2: 6, 3: 7}, {1: 12, 4: 20}
    amounts = authored_projections(plan, live)
    assert amounts[1] == {"planned_xp": 5, "configured_xp": 12, "author_once_xp": 12}
    records = {
        key: val | {"reward": {"raw_xp": raw, "fixed_candidate": fixed}}
        for key, val, raw, fixed in (
            (1, amounts[1], 100, True),
            (2, amounts[2], 200, False),
            (3, amounts[3], -1, False),
            (4, amounts[4], None, False),
        )
    }
    r = summarize(set(records), records)
    assert r["missions"] == 4 and r["configured_xp"] == 32 and r["unconfigured_plan_xp"] == 13
    assert r["author_once_xp"] == 45 and r["planned_reference_xp"] == 18
    assert r["raw_positive_xp"] == 300 and r["raw_fixed_positive_candidate_xp"] == 100
    assert r["raw_negative"] == 1 and r["raw_unverified"] == 1
    assert r["raw_max"] == 200


def test_role_cohort_counts_once_and_excludes_blocked_or_ineligible():
    """Project only verified level/profession facts, preserving separate role alternatives."""
    records = {
        k: {
            "admission": gate,
            "reward": {"raw_xp": xp, "fixed_candidate": False},
            "planned_xp": xp,
            "configured_xp": None,
            "author_once_xp": xp,
        }
        for k, gate, xp in (
            (1, {"verified": True, "blocked": [], "access": {"min_level": 1}}, 5),
            (2, {"verified": True, "blocked": [], "access": {"min_level": 4, "professions": [1]}}, 7),
            (3, {"verified": True, "blocked": [], "access": {"min_level": 5}}, 13),
            (4, {"verified": True, "blocked": ["Camp"], "access": {"min_level": 1}}, 99),
            (5, {"verified": False, "blocked": [], "access": {"min_level": 1}}, 99),
        )
    }
    projection = cohort(records.keys(), records, 4, {(1, 0), (1, 1), (2, 0)})
    assert projection["any_model"]["missions"] == 2 and projection["any_model"]["raw_positive_xp"] == 12
    assert projection["models"]["1:0"]["missions"] == 2
    assert projection["models"]["1:1"]["missions"] == 2
    assert projection["models"]["2:0"]["missions"] == 1
    assert projection["models"]["2:0"]["raw_positive_xp"] == 5


def test_reward_evidence_refuses_conflict_and_unsupported_fixed_fields():
    """A raw numerical amount does not become an approved award."""
    base = {"m_Id": 1, "m_BonusID": 10, "m_LimitID": 1, "m_NextMisID": [-1]}
    mounted = {"BonusID": 10, "LimitID": 1}
    bonus = {
        "m_Id": 10,
        "m_Exp": 100,
        "m_Money": 10,
        "m_SkillSoul": 0,
        "m_ChoosedID": -1,
        "m_GoldIssueRandomId": -1,
        "m_ProItemID": [-1],
        "m_ProNum": [-1],
        "m_ItemID": [-1],
        "m_ItemNum": [-1],
        "m_ToolID": [-1],
        "m_ToolNum": [-1],
        "m_TitleID": -1,
    }
    record = reward_evidence(base, mounted, {}, bonus, "speak")
    assert record["raw_xp"] == 100 and record["fixed_candidate"] is True
    record = reward_evidence(base, mounted, {}, bonus | {"m_TitleID": 7}, "speak")
    assert record["raw_xp"] == 100 and record["fixed_candidate"] is False
    assert not reward_evidence(base, mounted, {}, bonus, "reach_level")["fixed_candidate"]
    assert reward_evidence(base, mounted | {"BonusID": 11}, {}, bonus, "speak")["raw_xp"] is None


def test_source_admission_review_preserves_local_resolution_and_conflict():
    """The reused compiler must reproduce the exact audit before cohort inclusion."""
    base = {"m_Id": 20, "m_LimitID": 30, "m_BonusID": 40, "m_NextMisID": [-1]}
    mounted = {"LimitID": 30, "BonusID": 40}
    limit = {
        "m_Id": 30,
        "m_LowLevel": 5,
        "m_ProfessionID": -1,
        "m_RaceID": -1,
        "m_IsLoop": -1,
        "m_PreMisIDOr": [10, 11],
        "m_PreMisIDAnd": [-1],
        "m_PreMisIDNot": [-1],
    }
    catalog = {
        20: (False, {}, (1, 13)),
        10: (False, {"NextMisID0": 20}, (1, 1)),
        11: (True, {"NextMisID0": 20}, (1, 1)),
    }
    policy = GatePolicy(allow_server_subset=True)
    audit = {
        "limit_id": 30,
        "relation": "same_parents",
        "blocked": [],
        "local": ["server_subset"],
        "duplicates": [],
        "access": {"min_level": 5, "any_of": [10]},
    }
    args = (20, base, mounted, limit, catalog, {0: 0}, {10, 11}, policy)
    checked = admission_evidence(*args, audit)
    assert checked["verified"] and checked["local"] == ["server_subset"]
    assert not admission_evidence(*args, audit | {"access": {"min_level": 1, "any_of": [10]}})["verified"]


def test_runtime_numeric_filter_preserves_actual_role_and_target_level():
    """Configured admission is independent of the source and still filters by role."""
    mission = MissionProfile(
        1,
        2,
        None,
        None,
        None,
        0,
        None,
        start_professions=(1, 2),
        reach_level=10,
        access=MissionAccess(professions=(2, 3), min_level=4),
        client_accept=MissionClientAccept(1, 12, 2),
    )
    assert runtime_gate(mission)["access"] == {"min_level": 12, "professions": [2]}
    assert runtime_gate(
        MissionProfile(1, 3, None, None, None, 0, None, start_professions=(1,), transfer_profession=2)
    ) == {
        "verified": False,
        "blocked": ["profession_conflict"],
    }


def test_full_budget_scope_keeps_four_disjoint_groups_and_model_bounds():
    """A summary must count baseline and external live IDs in the union only once."""
    planned, live = {1: 2, 2: 3, 3: 4}, {1: object(), 4: object()}
    amounts = authored_projections(planned, {1: 7, 4: 11})
    gate = {"verified": True, "blocked": [], "access": {"min_level": 1}}
    records = {
        key: row
        | {
            "goal": "speak" if key in planned else None,
            "reward": {"raw_xp": 5, "fixed_candidate": True},
            "admission": gate,
            "runtime_gate": gate,
        }
        for key, row in amounts.items()
    }
    levels = {key: {"m_Id": key, "m_ExpNeed": 10} for key in range(1, 800)}
    settings = {
        "creation_models": {(1, 0)},
        "combat": {"targets": [{"experience": 5}]},
        "starting_stats": {
            "1:0": {"max_hp": 10, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}
        },
    }
    pending = {"2": {"offer": {"npc": 1}}, "3": {"offer": None}}
    report = economy_report(planned, live, records, pending, levels, settings)
    assert sum(map(len, report["membership"].values())) == 4
    assert report["totals"]["live_total"]["configured_xp"] == 18
    assert report["totals"]["baseline_total"]["planned_reference_xp"] == 9
    assert report["totals"]["union_total"]["author_once_xp"] == 25
    assert report["caps"][4]["xp_shortfalls"]["union_author"] == 5
    assert report["caps"][4]["live_runtime_level_only"]["models"]["1:0"]["author_once_upper_level"]["level"] == 2
    assert report["combat"] == {"targets": 1, "positive_targets": 1, "one_kill_each_xp": 5}


def test_progression_report_requires_exact_objective_membership():
    """A report from a different balance cannot silently alter rank or level counts."""
    records = {1: {"goal": "cultivation_rank"}, 2: {"goal": "reach_level"}}
    rank = {"required_role_level": 4, "author_mode": "direct_npc_rank_report"}
    level = {"reason": None, "role_progression": {"target": 4}, "queued_offer": True}
    report = {"rank_routes": {"1": rank}, "level_routes": {"2": level}}
    assert objective_cohort(report, 4, {1, 2}, records) == {
        "rank_missions": 1,
        "rank_author_routes": 1,
        "level_missions": 1,
        "level_queued": 1,
    }
    with pytest.raises(ValueError):
        objective_cohort(report | {"level_routes": {"1": level}}, 4, {1, 2}, records)


def test_unreferenced_bonus_is_distinct_from_missing_source():
    """A verified absence of a bonus is different from an unresolved positive reference."""
    base = {"m_Id": 1, "m_BonusID": -1, "m_LimitID": 1, "m_NextMisID": [-1]}
    row = reward_evidence(base, {"BonusID": -1, "LimitID": 1}, {}, None, "speak")
    assert row["source_verified"] and row["reason"] == "bonus_unreferenced" and row["raw_xp"] is None
    summary = summarize({1}, {1: {"planned_xp": 1, "configured_xp": None, "author_once_xp": 1, "reward": row}})
    assert summary["base_sources_verified"] == 1 and summary["raw_unreferenced"] == 1 and summary["raw_unverified"] == 0


def test_profile_history_uses_saved_route_without_repaying_legacy_predecessor():
    """A migrated already accepted objective retains its earlier checked route."""
    missions = {
        1: MissionProfile(1, 1, None, None, None, 100, None),
        2: MissionProfile(1, 2, None, None, None, 50, None, start_professions=(1,)),
        3: MissionProfile(1, 3, None, None, None, 4, 2, legacy_predecessor_id=1),
    }
    models = {"2:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    saved = {"2:0": {"stages": {1: TURNED_IN, 3: ACCEPTED}}}
    rows = target_histories(missions, models, (1, 3), saved_states=saved)["models"]["2:0"]
    assert rows[1]["reason"] == "already_turned_in"
    assert rows[3]["turn_ins"] == [3]
    assert rows[3]["resource_estimate"]["experience"] == 4


def test_profile_history_keeps_optional_choice_separate_from_ordinary_route(alternative_choice_missions):
    """The selected menu route remains open before the old ordinary predecessor."""
    levels = {"1:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    saved = {"1:0": {"stages": {1: TURNED_IN, 2: TURNED_IN, 4: COMPLETED}, "choices": {2: 4}}}
    rows = target_histories(alternative_choice_missions, levels, (3, 4, 6), saved_states=saved)["models"]["1:0"]
    assert rows[3]["reason"] == "choice_selected_other_branch"
    assert rows[4]["turn_ins"] == [4]
    assert rows[6]["turn_ins"] == [4, 6]


def test_a_saved_acceptance_never_reissues_its_paid_entry_or_inventory():
    """Flag the exact missing material without paying the entry fee a second time."""
    carry = ItemOperationTarget(kind="deliver", item_id=17, count=2, source_id=1, issue_at_accept=True)
    exchange = ItemOperationTarget(
        kind="exchange",
        item_id=32,
        count=1,
        source_id=1,
        entry_fee_silver=7,
        payment={"item_id": 31, "quantity": 2},
    )
    quest = MissionProfile(1, 23, None, None, None, 4, None, item_operation=carry, silver=5)
    paid = MissionProfile(1, 24, None, None, None, 0, None, item_operation=exchange)
    snapshot = {"stages": {23: ACCEPTED, 24: ACCEPTED}, "silver": 0, "items": {17: 1, 31: 2}}
    report = path_resources([quest, paid], 1, None, snapshot=snapshot)
    assert report["fees"] == 0
    assert report["required_items"] == {17: 2, 31: 2}
    assert report["first_unfunded_operation"] == {
        "mission_id": 23,
        "kind": "item",
        "item_id": 17,
        "need": 2,
        "available": 1,
    }


def test_debug_payout_kind_remains_visible_without_converting_zero_reward():
    """Show explicit sample awards but preserve a terminal with no configured payout."""
    path = [
        MissionProfile(1, 23, None, None, None, 4, None, silver=5),
        MissionProfile(1, 24, None, None, None, 0, 23),
    ]
    report = path_resources(path, 1, None, test_rewards={23})
    assert report["reward_provenance"] == {23: "local_test_policy", 24: "none"}
