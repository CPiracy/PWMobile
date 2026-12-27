"""Verify whole-character histories independently of offer and reward activation."""

import pytest
from quest_access_paths import analyze_paths, plan_history, prove

from pwm.config.mission_access import MissionAccess
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN


def assignment(**fields):
    """Make a default no-predecessor gate with explicit minimum level."""
    return {"access": {"min_level": 1, **fields}, "blocked": []}


def gate(**fields):
    """Create an independent threshold or branch for a synthetic graph."""
    return MissionAccess(**fields)


def test_choice_cannot_be_merged_with_its_excluded_ancestor():
    """Backtrack to another entrance when a shorter route chooses a forbidden ancestor."""
    gates = {
        1: gate(),
        2: gate(professions=(0,)),
        3: gate(any_of=(1, 2)),
        4: gate(any_of=(3,), excluded=(1,)),
    }
    assert plan_history(gates, 4, 0, 1).steps == (2, 3, 4)
    refused = plan_history(gates, 4, 1, 1)
    assert refused.reason == "cycle_or_exclusion+profession"
    assert refused.profession_blockers == ((2, (0,)),)
    assert refused.order_conflicts == ((3, 1, "excluded"),)
    assert not plan_history(gates, 4, 0, 1).order_conflicts
    result = plan_history(gates, 4, 0, 1, limit=1)
    assert result.reason == "search_limit" and not result.steps


def test_all_parents_need_one_possible_order_with_one_profession():
    """Order two asymmetric siblings correctly and count their common ancestor once."""
    gates = {1: gate(), 2: gate(any_of=(1,), excluded=(3,)), 3: gate(any_of=(1,), min_level=4), 4: gate(all_of=(2, 3))}
    assert plan_history(gates, 4, 0, 4).steps == (1, 2, 3, 4)
    assert not plan_history(gates, 4, 0, 3).steps
    gates[3] = gate(any_of=(1,), excluded=(2,))
    assert not plan_history(gates, 4, 0, 4).steps
    gates[2], gates[3] = gate(professions=(1,)), gate(professions=(2,))
    for job in (1, 2):
        blocked = plan_history(gates, 4, job, 4)
        assert not blocked.steps and blocked.reason == "profession"
        assert blocked.profession_blockers == (((3, (2,)),) if job == 1 else ((2, (1,)),))


def test_cycles_get_no_free_initial_completion():
    """Find an external alternative or keep the cycle unresolved."""
    gates = {1: gate(any_of=(2,)), 2: gate(any_of=(1, 50))}
    held = plan_history(gates, 1, 0, 1)
    assert not held.steps and held.missing == (50,)
    assert held.order_conflicts == ((2, 1, "already_ordered"),)
    gates[50] = gate()
    assert plan_history(gates, 1, 0, 1).steps == (50, 2, 1)


def test_bulk_paths_distinguish_held_levels_and_nominal_payout_without_double_spending():
    """Emit one independently replayed proof per eligible profession and goal."""
    records = {
        1: assignment(),
        2: assignment(any_of=[1], professions=[0]),
        3: assignment(any_of=[1], min_level=4),
        4: assignment(all_of=[2, 3]),
        5: {"blocked": ["IsLoop"]},
        6: assignment(any_of=[5, 999]),
    }
    prices = {k: {"experience": k, "silver": 1} for k in records}
    result = analyze_paths(records, prices, professions=[0, 1], level=4)
    assert result["summary"]["proved"] == 4 and result["summary"]["pairs"] == 6
    assert result["summary"]["held"] == 1 and result["summary"]["unresolved"] == 1
    proof = result["missions"][4]["paths"][0]
    assert proof["professions"] == [0] and proof["level_required"] == 4
    assert sorted(proof["steps"]) == [1, 2, 3, 4]
    assert proof["nominal"] == {"experience": 10, "silver": 4}
    assert result["missions"][6]["missing"] == [5, 999]
    assert result["missions"][5]["held"] == ["IsLoop"]
    assert analyze_paths(records, prices, professions=[0, 1], level=1)["summary"]["proved"] == 2


@pytest.mark.parametrize("jobs,level", [([], 1), ([True], 1), ([0, 0], 3), ([0], 0), ([-1], 1)])
def test_reject_invalid_scenario_selectors(jobs, level):
    """Reject ambiguous cohort counts or invalid level boundaries."""
    with pytest.raises(ValueError):
        analyze_paths({}, {}, professions=jobs, level=level)


def test_large_branch_family_has_the_same_proof_as_one_route():
    """Prove thousands of independent children without hardcoded mission selectors."""
    records = {1: assignment()} | {key: assignment(any_of=[1]) for key in range(2, 1002)}
    prices = {k: {"experience": 0, "silver": 2} for k in records}
    result = analyze_paths(records, prices, professions=list(range(15)), level=1)
    assert result["summary"]["pairs"] == 15015
    assert result["missions"][1001]["paths"] == [
        {
            "steps": [1, 1001],
            "professions": list(range(15)),
            "level_required": 1,
            "nominal": {"experience": 0, "silver": 4},
        }
    ]


@pytest.mark.parametrize("stage", [ACCEPTED, COMPLETED, TURNED_IN])
def test_saved_exclusion_checks_started_missions_even_outside_new_catalog(stage):
    """Treat every saved stage of the excluded mission as an actual obstacle."""
    result = plan_history({2: gate(excluded=(50,))}, 2, 0, 1, initial_stages={50: stage})
    assert result.reason == "saved_exclusion" and result.missing == (50,)


def test_saved_members_only_witness_paid_predecessors_and_resume_active_target():
    """A paid old route counts once, while an active goal is still eligible to finish."""
    gates = {2: gate(all_of=(50,)), 3: gate(all_of=(2,))}
    initial = {50: TURNED_IN, 2: ACCEPTED}
    witness = plan_history(gates, 3, 0, 1, initial_stages=initial)
    assert witness.steps == (2, 3)
    assert prove(gates, witness.steps, 0, initial_stages=initial) == 1
    assert plan_history(gates, 3, 0, 1, initial_stages={50: ACCEPTED}).missing == (50,)
    settled = plan_history(gates, 2, 0, 1, initial_stages={2: TURNED_IN})
    assert settled.reason == "already_turned_in"


def test_a_chosen_optional_route_keeps_its_own_prerequisites():
    """Choose one admission variant without requiring the ordinary route as well."""
    gates = {1: gate(), 2: gate(), 3: gate(all_of=(2,), excluded=(1,))}
    alternatives = {3: (gates[3], gate(all_of=(1,), excluded=(2,)))}
    stages = {1: TURNED_IN}
    witness = plan_history(gates, 3, 0, 1, initial_stages=stages, variants=alternatives)
    assert witness.steps == (3,)
    assert prove(gates, witness.steps, 0, initial_stages=stages, variants=alternatives) == 1


@pytest.mark.parametrize(("dialogue", "battle"), [(200, 100), (100, 200)])
def test_interleaved_dialogues_reuse_the_already_required_battle_receipt(dialogue, battle):
    """Keep the former dialogue entrance without expanding every skip before its required fight."""
    gates = {1: gate(), 2: gate(any_of=(1,))}
    order = [1, 2]
    for index in range(20):
        talk, fight = dialogue + index, battle + index
        gates[talk] = gate(any_of=tuple(order[-2:]))
        gates[fight] = gate(any_of=(talk,), all_of=(order[-1],))
        order.extend((talk, fight))

    history = plan_history(gates, order[-1], 0, 1, limit=64)

    assert history.reason is None
    assert history.steps == tuple(order)
    assert prove(gates, history.steps, 0) == 1


def test_independent_prerequisites_fit_a_small_history_search_budget():
    """Find one valid order without enumerating all permutations of independent payments."""
    gates = {key: gate() for key in range(1, 13)}
    gates[999] = gate(all_of=tuple(gates))
    witness = plan_history(gates, 999, 0, 1, limit=30)
    assert witness.reason is None
    assert witness.steps[-1] == 999 and len(witness.steps) == len(gates)
    assert prove(gates, witness.steps, 0) == 1
