"""Verify that current coverage, graph candidates and turn-ins stay separate."""

from types import SimpleNamespace

from quest_impact_ledger import build_ledger
from test_quest_unlock_forecast import pending


def test_current_ledger_retains_unknown_client_bridges_and_separates_passage():
    """Keep missing client facts out of the forecast while allowing a valid OR route."""
    catalog = {
        1: (False, {}, (3, 3)),
        2: (False, {}, (3, 3)),
        3: (False, {}, (3, 3)),
        4: (False, {}, (3, 3)),
        5: (False, {}, (2, 8)),
        6: (False, {}, (2, 8)),
        7: (False, {}, (2, 13)),
        70: (True, {"NextMisID0": 2}, (3, 3)),
        100: (False, {"NextMisID0": 70}, (3, 3)),
    }
    configured = {70, 100, 999}
    old = {
        1: pending("speak", "pending_parent", parents=(100,), offer={}),
        2: pending("speak", "pending_parent", parents=(70,), offer={}),
        3: pending("speak", "pending_parent", parents=(100, 70), alternative=True, offer={}),
        5: pending("reach_level", "pending_parent", parents=(100,), offer={}),
        6: pending("reach_level", "pending_parent", parents=(100,), offer={}),
        7: pending("cultivation_rank", "pending_parent", parents=(100,), offer={}),
    }
    old[1]["dependency"]["fields"]["client_steps"] = [70]
    package = SimpleNamespace(
        pending=old,
        goals={
            5: SimpleNamespace(kind="reach_level", stage=0, level=35),
            6: SimpleNamespace(kind="reach_level", stage=1, level=1),
        },
    )
    inspection = {
        "missions": [
            {"mission_id": key, "possible_mode": "manual", "predecessors": [], "references": None}
            for key in range(1, 8)
        ],
    }

    report = build_ledger(
        catalog, configured, {1}, inspection, package, confirmed={4, 100}, level_cap=4, cultivation_available=False
    )

    assert report["coverage"]["server_configured"] == 1
    assert report["coverage"]["known_type_pair_missing"] == 7
    assert report["coverage"]["client_only_configured_ids"] == [70]
    assert report["coverage"]["outside_catalog_configured_ids"] == [999]
    assert report["confirmation"]["currently_configured_ids"] == [100]
    assert report["confirmation"]["outside_current_profile_ids"] == [4]
    assert report["forecast"]["baseline"] == [3]
    assert report["forecast"]["all_repairs"]["both"]["ids"] == []
    causes = {row["mission_id"]: row["first_blocker"] for row in report["missions"]}
    assert causes == {
        1: "client_bridge_unverified",
        2: "client_bridge_unverified",
        3: "author_binding",
        4: "missing_diagnostic",
        5: "above_current_level_cap",
        6: "above_current_level_cap",
        7: "cultivation_trial_missing",
    }


def test_current_ledger_counts_rotations_without_assuming_the_role_settled_them():
    """Use an ordinary alternative without conflating mounted and completed trades."""
    catalog = {
        1: (False, {"NextMisID0": 11, "NextMisID1": 12}, (3, 3)),
        2: (False, {"NextMisID0": 12}, (3, 3)),
        11: (False, {}, (3, 3)),
        12: (False, {}, (3, 3)),
    }
    package = SimpleNamespace(
        pending={
            11: pending("speak", "pending_parent", parents=(1,), offer={}),
            12: pending("speak", "pending_parent", parents=(1, 2), alternative=True, offer={}),
        },
        goals={},
    )
    inspection = {"missions": [{"mission_id": key, "possible_mode": "manual"} for key in (11, 12)]}

    report = build_ledger(catalog, {2}, (), inspection, package, recurring_ids={1})

    assert report["coverage"]["server_configured"] == 2
    assert report["coverage"]["recurring_server_configured"] == 1
    assert report["coverage"]["server_missing"] == 2
    assert report["forecast"]["baseline"] == [12]
    assert report["missions"][0]["first_blocker"] == "recurring_attempt_unverified"
    assert report["missions"][0]["unverified_recurring_parents"] == [1]
    assert report["missions"][1]["unverified_recurring_parents"] == []


def test_daily_and_trade_objectives_have_separate_counters_without_permanent_access():
    """Include each mounted ID once without assuming that daily tasks are already complete."""
    catalog = {key: (False, {}, (3, 3)) for key in (1, 2, 3, 4)}
    package = SimpleNamespace(pending={4: pending("speak", "pending_parent", parents=(2,), offer={})}, goals={})
    inspection = {"missions": [{"mission_id": 4, "possible_mode": "manual"}]}
    report = build_ledger(catalog, {2, 3}, (), inspection, package, recurring_ids={1}, daily_ids={2})
    assert report["coverage"]["server_configured"] == 3
    assert report["coverage"]["recurring_server_configured"] == 2
    assert report["coverage"]["trade_server_configured"] == 1
    assert report["coverage"]["daily_server_configured"] == 1
    assert report["coverage"]["server_missing"] == 1
    assert report["forecast"]["baseline"] == []
    assert report["missions"][0]["unverified_recurring_parents"] == [2]


def test_repair_forecast_reports_verified_source_level_separately():
    """Keep author forecasts intact while finding their known ordinary level gates."""
    catalog = {key: (False, {}, (3, 3)) for key in (1, 2, 3, 4, 100)}
    reasons = {key: pending("speak", "unverified_dialogue", parents=(100,)) for key in (1, 2, 3, 4)}
    package = SimpleNamespace(goals={}, pending=reasons)
    inspection = {
        "missions": [
            {"mission_id": key, "possible_mode": "manual", "references": {"limit_id": key}} for key in (1, 2, 3, 4)
        ],
    }

    report = build_ledger(
        catalog,
        {100},
        {1},
        inspection,
        package,
        level_cap=4,
        source_limits={1: (1, 4), 2: (2, 9), 3: (17, 1)},
    )

    (group,) = report["ranked_waves"]
    assert group["ids"] == [1, 2, 3, 4]
    assert group["source_level"] == {"at_or_below_cap": [1], "above_cap": [2], "unknown": [3, 4]}
    assert report["source_level_review"] == {"cap": 4, "matched_limits": 2}
    assert [row["source_minimum_level"] for row in report["missions"]] == [4, 9, None, None]
