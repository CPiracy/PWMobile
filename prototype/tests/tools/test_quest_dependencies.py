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
