"""Compare saved quest packages without inferring gameplay or counting client steps."""

import json

import pytest
import tomlkit
from quest_batch_report import compare_packages


def write_package(directory, *, offers, goals, payouts, pending, audit_missing, configured_without_offer=()):
    """Write a small package containing both author decisions and post-load evidence.

    Args:
        directory: Destination fixture directory.
        offers: Explicit author offers by ID.
        goals: Priced goal groups.
        payouts: Exact authored payout tables.
        pending: Batch refusals by ID and their independent blocking condition.
        audit_missing: Mission IDs omitted by the loaded profile.
        configured_without_offer: Loaded IDs without authored offers.

    Returns:
        Package directory for comparison.
    """
    directory.mkdir()
    plan = {"goals": goals, "payouts": payouts, "offers": {str(key): value for key, value in offers.items()}}
    active = (offers.keys() - set(audit_missing)) | set(configured_without_offer)
    goal_by_id = {key: goal for group in goals for key in group["ids"] for goal in [group["kind"]]}
    batch = {
        "previous": len(offers),
        "added": [],
        "remaining": len(pending),
        "pending": {
            str(key): {"goal": goal_by_id[key], "reason": reason, "dependency": {"blocked": blocked}}
            for key, (reason, blocked) in pending.items()
        },
    }
    audit = {
        "admission": "unverified",
        "baseline_missing": len(goal_by_id),
        "remaining_missing": len(audit_missing),
        "newly_configured": len(active),
        "planned_offers": len(offers),
        "offered_but_missing": sorted(offers.keys() & set(audit_missing)),
        "configured_without_offer": list(configured_without_offer),
        "missions": [
            {
                "mission_id": key,
                "goal": {"kind": goal_by_id[key]},
                "mis_type": 4,
                "logic_type": 3,
                "possible_mode": "npc",
            }
            for key in audit_missing
        ],
    }
    (directory / "balance.toml").write_text(tomlkit.dumps(plan), encoding="utf-8")
    (directory / "batch.json").write_text(json.dumps(batch), encoding="utf-8")
    (directory / "audit.json").write_text(json.dumps(audit), encoding="utf-8")
    return directory


def test_compare_loaded_packages(tmp_path):
    """Distinguish changes in authored rules, payouts, and actual loaded mission IDs.

    Args:
        tmp_path: Isolated directory for before and after reports.
    """
    prices = {"local": {"experience": 10, "silver": 20}, "task": {"experience": 5, "silver": 0}}
    goals = [
        {"kind": "reach", "pay": "local", "radius": 3, "ids": [1, 5]},
        {"kind": "speak", "pay": "task", "ids": [2, 3, 4, 6, 7, 8]},
    ]
    baseline = write_package(
        tmp_path / "baseline",
        offers={1: {"client_steps": [100, 101]}, 2: {}, 5: {}, 8: {}},
        goals=goals,
        payouts=prices,
        pending={
            3: ("pending_parent", None),
            4: ("unsupported_action", "trigger"),
            6: ("other", None),
            7: ("unsupported_action", None),
        },
        audit_missing=[3, 4, 7, 8],
        configured_without_offer=[6],
    )
    current = write_package(
        tmp_path / "current",
        offers={1: {"client_steps": [100, 101], "correct_contact_height": "both"}, 3: {}, 5: {}, 8: {}},
        goals=[
            {"kind": "reach", "pay": "local", "radius": 4, "ids": [1]},
            {"kind": "reach", "pay": "local", "radius": 3, "ids": [5]},
            goals[1],
        ],
        payouts=prices | {"local": {"experience": 15, "silver": 20}},
        pending={
            2: ("pending_parent", None),
            4: ("unsupported_action", "trigger"),
            6: ("other", None),
            7: ("unsupported_action", None),
        },
        audit_missing=[2, 4, 7],
        configured_without_offer=[6],
    )
    with (current / "balance.toml").open("a", encoding="utf-8") as file:
        file.write("\n[access.5]\nmin_level = 6\n")
    report = compare_packages(baseline, current)
    assert report["active"] == {
        "added": [3, 8],
        "lost": [2],
        "changed_rules": [1, 5],
        "changed_rewards": [1, 5],
        "without_comparable_authored_rules": [6],
    }
    assert report["baseline"]["selected"] == 4
    assert report["baseline"]["active"] == 4
    assert report["baseline"]["remaining"] == 4
    assert report["baseline"]["audit_only_pending"] == [8]
    assert report["baseline"]["batch_only_pending"] == [6]
    assert report["current"]["active"] == 5
    assert report["current"]["remaining"] == 3
    assert report["changed_keys"]["rules"] == {
        "access.min_level": {"count": 1, "examples": [5]},
        "goal.radius": {"count": 1, "examples": [1]},
        "offer.correct_contact_height": {"count": 1, "examples": [1]},
    }
    assert report["changed_keys"]["rewards"] == {"experience": {"count": 2, "examples": [1, 5]}}
    speak = report["mechanics"]["speak"]
    assert speak["baseline"]["remaining"] == 4
    assert speak["baseline"]["reason"] == {
        "pending_parent": {"count": 1, "examples": [3]},
        "unsupported_action": {"count": 2, "examples": [4, 7]},
    }
    assert speak["baseline"]["blocked"] == {"trigger": {"count": 1, "examples": [4]}}
    assert speak["baseline"]["without_batch_diagnostic"] == [8]
    assert report["mechanics"]["reach"]["current"]["active"] == 2
    assert json.dumps(compare_packages(baseline, current)) == json.dumps(report)


@pytest.mark.parametrize("field, value", [("remaining_missing", 2), ("offered_but_missing", [1])])
def test_reject_inconsistent_audit(tmp_path, field, value):
    """Refuse to convert inconsistent audit evidence into claimed configuration.

    Args:
        tmp_path: Isolated package directory.
        field: Corrupted audit field.
        value: Contradictory value.
    """
    directory = write_package(
        tmp_path / "package",
        offers={1: {}},
        goals=[{"kind": "speak", "pay": "task", "ids": [1, 2]}],
        payouts={"task": {"experience": 1, "silver": 1}},
        pending={2: ("pending_parent", None)},
        audit_missing=[2],
    )
    path = directory / "audit.json"
    audit = json.loads(path.read_text(encoding="utf-8"))
    audit[field] = value
    path.write_text(json.dumps(audit), encoding="utf-8")
    with pytest.raises(ValueError):
        compare_packages(directory, directory)
