"""Check quest access across roots, alternatives and incompatible histories."""

import pytest
from quest_dependencies import analyze


def statuses(requirements, **checkpoint):
    """Return the reported status of every requested quest.

    Args:
        requirements: Synthetic mission rules indexed by mission ID.
        checkpoint: Optional completed and started mission IDs.

    Returns:
        Reported status by requested mission ID.
    """
    result = analyze(requirements, **checkpoint)
    return {key: result[key]["status"] for key in requirements}


def test_chain_starts_from_an_empty_requirement():
    """Include a quest with no admission conditions as a reachable first step."""
    requirements = {
        1: {},
        2: {"all_of": [1]},
        3: {"any_of": [2]},
    }
    assert statuses(requirements) == {1: "reachable", 2: "reachable", 3: "reachable"}
    assert statuses(requirements, completed=[1, 2]) == {1: "completed", 2: "completed", 3: "reachable"}


def test_independent_branches_converge_through_either_or_both():
    """Allow an OR join and an AND join when both branches can be completed."""
    requirements = {
        10: {},
        11: {"all_of": [10]},
        12: {"all_of": [10]},
        13: {"any_of": [11, 12]},
        14: {"all_of": [11, 12]},
    }
    assert statuses(requirements) == dict.fromkeys(requirements, "reachable")


def test_mutually_exclusive_branches_cannot_share_one_completion_history():
    """Keep individual routes available while rejecting their impossible AND join."""
    requirements = {
        20: {},
        21: {"all_of": [20], "excluded_missions": [22]},
        22: {"all_of": [20], "excluded_missions": [21]},
        23: {"all_of": [21, 22]},
        24: {"any_of": [21, 22]},
    }
    assert statuses(requirements) == {
        20: "reachable",
        21: "reachable",
        22: "reachable",
        23: "blocked",
        24: "reachable",
    }
    assert statuses(requirements, completed=[20, 21]) == {
        20: "completed",
        21: "completed",
        22: "blocked",
        23: "blocked",
        24: "reachable",
    }
    assert analyze(requirements, completed=[20], started=[21])[22]["status"] == "blocked"


def test_unilateral_exclusion_can_be_satisfied_by_ordering():
    """An exclusion at admission need not forbid the two quests in both orders."""
    requirements = {
        30: {"excluded_missions": [31]},
        31: {},
        32: {"all_of": [30, 31]},
    }
    assert statuses(requirements) == dict.fromkeys(requirements, "reachable")
    assert statuses(requirements, completed=[31]) == {30: "blocked", 31: "completed", 32: "blocked"}


def test_missing_dependencies_and_unknown_rules_propagate_only_when_needed():
    """Preserve uncertainty without suppressing a known usable OR alternative."""
    requirements = {
        40: {},
        41: {"all_of": [99]},
        42: None,
        43: {"all_of": [42]},
        44: {"any_of": [99, 40]},
        45: {"any_of": [99, 42]},
    }
    assert statuses(requirements) == {
        40: "reachable",
        41: "unknown",
        42: "unknown",
        43: "unknown",
        44: "reachable",
        45: "unknown",
    }
    assert statuses(requirements, completed=[42])[43] == "reachable"


def test_cycle_with_an_or_entry_has_a_route_but_an_unseeded_cycle_does_not():
    """Separate externally reachable cycles from circular mandatory prerequisites."""
    requirements = {
        50: {},
        51: {"any_of": [50, 52]},
        52: {"all_of": [51]},
        53: {"all_of": [54]},
        54: {"all_of": [53]},
        55: {"all_of": [50, 56]},
        56: {"all_of": [55]},
        57: {"all_of": [57]},
    }
    assert statuses(requirements) == {
        50: "reachable",
        51: "reachable",
        52: "reachable",
        53: "blocked",
        54: "blocked",
        55: "blocked",
        56: "blocked",
        57: "blocked",
    }
    result = statuses(requirements, completed=[53])
    assert (result[53], result[54]) == ("completed", "reachable")


@pytest.mark.parametrize(
    ("completed", "started", "expected"),
    [
        ([], [], "reachable"),
        ([61], [], "reachable"),
        ([62], [], "reachable"),
        ([64], [], "blocked"),
        ([], [64], "blocked"),
    ],
)
def test_mandatory_alternative_and_exclusion_groups_are_combined(completed, started, expected):
    """Require both positive groups and honor exclusions at the checkpoint."""
    requirements = {
        61: {},
        62: {},
        63: None,
        64: {},
        65: {"all_of": [61], "any_of": [62, 63], "excluded_missions": [64]},
        66: {"all_of": [63], "any_of": [61, 62]},
    }
    result = statuses(requirements, completed=completed, started=started)
    assert result[65] == expected
    assert result[66] == "unknown"


@pytest.mark.parametrize("prior", [137, 705, 713, 1982])
def test_documented_916_merge_accepts_a_completed_alternative(prior):
    """Exercise the OR predecessor IDs recorded in quest-runtime.md for the merge.

    Args:
        prior: Simulated completed predecessor at this checkpoint.
    """
    requirements = {
        137: None,
        705: None,
        713: None,
        1982: None,
        916: {"any_of": [137, 705, 713, 1982]},
    }
    assert statuses(requirements)[916] == "unknown"
    result = statuses(requirements, completed=[prior])
    assert result[prior] == "completed" and result[916] == "reachable"


@pytest.mark.parametrize(
    ("requirements", "checkpoint", "expected_status", "expected_obstacle"),
    [
        (
            {1: {"all_of": [2]}, 2: {"all_of": [3]}, 3: {"all_of": [2]}},
            {},
            "blocked",
            {"kind": "cycle", "path": [1, 2, 3, 2]},
        ),
        ({1: {"all_of": [2]}, 2: {"all_of": [99]}}, {}, "unknown", {"kind": "missing", "path": [1, 2, 99]}),
        ({1: {"all_of": [2]}, 2: None}, {}, "unknown", {"kind": "unknown", "path": [1, 2]}),
        ({1: {"all_of": [2]}, 2: {}}, {"uncertain": [2]}, "unknown", {"kind": "unknown", "path": [1, 2]}),
        (
            {1: {"all_of": [2]}, 2: {"excluded_missions": [3]}, 3: {}},
            {"started": [3]},
            "blocked",
            {"kind": "excluded", "path": [1, 2, 3]},
        ),
        ({1: {"all_of": [2]}, 2: {}}, {"blocked": [2]}, "blocked", {"kind": "gate", "path": [1, 2]}),
    ],
    ids=["cycle", "missing", "unknown-rule", "uncertain-gate", "started-exclusion", "blocked-gate"],
)
def test_explain_reports_one_obstacle_path(requirements, checkpoint, expected_status, expected_obstacle):
    """Follow the blocking dependency to its cycle, missing rule or denied admission."""
    result = analyze(requirements, explain=1, **checkpoint)
    assert result[1]["status"] == expected_status
    assert result[1]["obstacle"] == expected_obstacle
    assert all("obstacle" not in row for key, row in result.items() if key != 1)
    assert all("obstacle" not in row for row in analyze(requirements, **checkpoint).values())


def test_explain_identifies_incompatible_histories_at_the_and_join():
    """Trace an inaccessible AND join to the incompatible prerequisite histories."""
    requirements = {
        1: {"all_of": [2]},
        2: {"all_of": [3, 4]},
        3: {"excluded_missions": [4]},
        4: {"excluded_missions": [3]},
    }
    result = analyze(requirements, explain=1)
    assert result[1]["status"] == "blocked"
    assert result[3]["status"] == result[4]["status"] == "reachable"
    assert result[1]["obstacle"]["kind"] == "incompatible"
    assert result[1]["obstacle"]["path"][:2] == [1, 2]
    assert all("obstacle" not in row for key, row in result.items() if key != 1)


def test_explain_does_not_report_a_cycle_bypassed_by_an_or_alternative():
    """Suppress obstacles for a reachable or completed explanation target."""
    requirements = {
        1: {"any_of": [2, 3]},
        2: {"all_of": [1]},
        3: {},
        4: None,
        5: {"all_of": [5]},
    }
    result = analyze(requirements, explain=1)
    assert result[1]["status"] == "reachable"
    assert result[5]["status"] == "blocked"
    assert all("obstacle" not in row for row in result.values())
    completed = analyze(requirements, completed=[4], explain=4)
    assert completed[4]["status"] == "completed"
    assert all("obstacle" not in row for row in completed.values())


def test_explain_separates_uncertainty_from_a_definite_blocker():
    """Use a blocked mandatory gate but an unknown possible alternative."""
    requirements = {
        1: {"all_of": [2, 3]},
        2: None,
        3: {},
        4: {"any_of": [2, 3]},
    }
    blocked = analyze(requirements, blocked=[3], explain=1)
    assert blocked[1]["status"] == "blocked"
    assert blocked[1]["obstacle"] == {"kind": "gate", "path": [1, 3]}
    uncertain = analyze(requirements, blocked=[3], explain=4)
    assert uncertain[4]["status"] == "unknown"
    assert uncertain[4]["obstacle"] == {"kind": "unknown", "path": [4, 2]}


def test_explain_is_deterministic_across_equivalent_input_orderings():
    """Choose the same obstacle among several equal unmet requirements."""
    first = {1: {"all_of": [3, 2]}, 2: None, 3: None}
    second = {3: None, 2: None, 1: {"all_of": [2, 3]}}
    left = analyze(first, explain=1)[1]
    right = analyze(second, explain=1)[1]
    assert left["status"] == right["status"] == "unknown"
    assert left["obstacle"] == right["obstacle"]
    assert left["obstacle"]["kind"] == "unknown"
    assert left["obstacle"]["path"] in ([1, 2], [1, 3])
