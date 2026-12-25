"""Forecast independent action and route repairs without granting any mission."""

import pytest
from quest_unlock_forecast import forecast_unlocks


def pending(goal, reason, *, parents=(), sibling=None, alternative=False, blocked=None, offer=None):
    """Represent the persisted batch diagnostic for a synthetic mission."""
    return {
        "goal": goal,
        "reason": reason,
        "offer": offer,
        "dependency": {
            "parents": list(parents),
            "automatic_sibling": sibling,
            "fields": {"prerequisite_alternatives": list(parents)} if alternative else {},
            "blocked": blocked,
            "source": "local" if parents else "root",
        },
    }


def test_repairs_require_both_gates_and_preserve_and_or_sibling():
    """A newly feasible root must satisfy every prerequisite downstream."""
    rows = {
        1: pending("speak", "unsupported", blocked="trigger"),
        2: pending("speak", "pending_parent", parents=(1,), offer={}),
        3: pending("combat", "pending_parent", parents=(1, 200), alternative=True, sibling=2, offer={}),
        4: pending("combat", "pending_parent", parents=(2, 300), offer={}),
        5: pending("combat", "trigger", blocked="trigger", offer={}),
        6: pending("survey", "route skipped", blocked="route skipped"),
        7: pending("combat", "bad_geometry", parents=(5,), offer={}),
        8: pending("combat", "cyclic_dependency", parents=(9,), offer={}),
        9: pending("combat", "cyclic_dependency", parents=(8,), offer={}),
    }
    report = forecast_unlocks(rows, {200})
    assert report["baseline"] == []
    assert report["all_repairs"]["action_only"]["ids"] == []
    assert report["all_repairs"]["admission_only"]["ids"] == [5]
    assert report["all_repairs"]["both"]["ids"] == [1, 2, 3, 5, 6, 7]
    assert report["goal_repairs"]["speak"]["both"] == {
        "count": 3,
        "ids": [1, 2, 3],
        "downstream_count": 1,
    }
    assert report["single_mission_repairs"][1]["ids"] == [1, 2, 3]
    assert report["route_repairs"]["trigger"]["ids"] == [5]
    assert 4 not in report["all_repairs"]["both"]["ids"]
    assert report["action_evidence"]["unverified"] == 2


def test_baseline_is_excluded_and_existing_is_never_repaired():
    """Already feasible entries do not count as a repaired mechanism's effect."""
    report = forecast_unlocks(
        {
            1: pending("speak", "pending_parent", parents=(100,), offer={}),
            2: pending("speak", "unsupported", parents=(1,)),
            3: pending("combat", "pending_parent", parents=(2,), offer={}),
        },
        {100},
    )
    assert report["baseline"] == [1]
    assert report["goal_repairs"]["speak"]["action_only"]["ids"] == [2, 3]
    assert report["single_mission_repairs"][2]["count"] == 2
    with pytest.raises(ValueError, match="overlap"):
        forecast_unlocks({1: pending("speak", "unsupported")}, {1})


def test_alternative_sibling_remains_mandatory_even_if_it_is_an_alternative():
    """An alternative parent may never substitute for a mandatory automatic sibling."""
    report = forecast_unlocks(
        {
            1: pending("speak", "pending_automatic", parents=(10, 20), sibling=20, alternative=True, offer={}),
        },
        {10},
    )
    assert report["all_repairs"]["both"]["ids"] == []


def test_joint_repairs_count_shared_alternatives_once_and_find_joint_dependents():
    """Keep overlap and genuine joint unlocks distinct even when totals coincide."""
    rows = {
        1: pending("speak", "unsupported"),
        2: pending("defeat", "unsupported"),
        3: pending("reach", "pending_parent", parents=(1, 2), alternative=True, offer={}),
        4: pending("inspect", "pending_parent", parents=(1, 2), offer={}),
    }

    together = forecast_unlocks(rows, set(), repair_groups={"station": {1}, "combat": {2}})["combined_repairs"]

    assert [group["name"] for group in together["groups"]] == ["combat", "station"]
    assert together["groups"][0]["direct_ids"] == [2]
    assert together["groups"][1]["downstream_ids"] == [3]
    assert together["independent_ids"] == [1, 2, 3]
    assert together["shared_ids"] == [3]
    assert together["joint_only_ids"] == [4]
    assert together["combined"]["ids"] == [1, 2, 3, 4]


def test_fixed_unavailable_route_remains_closed_in_all_repair_scenarios():
    """Planning an action or an entrance cannot replace required runtime evidence."""
    rows = {
        1: pending("speak", "unsupported"),
        2: pending("defeat", "pending_parent", parents=(1,), offer={}),
        3: pending("reach", "pending_parent", parents=(1, 90), alternative=True, offer={}),
    }
    report = forecast_unlocks(rows, {90}, repair_groups={"story": {1, 2}}, unavailable={1})

    assert report["baseline"] == [3]
    assert report["all_repairs"]["both"]["ids"] == []
    assert report["combined_repairs"]["combined"]["ids"] == []
