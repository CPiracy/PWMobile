"""Keep pending dependency and action evidence independent."""

from pathlib import Path
from types import SimpleNamespace

import quest_batch_evidence as evidence
from compile_quest_balance import Goal
from quest_batch_report import Package


def test_pending_evidence_keeps_separate_reasons(monkeypatch):
    """Distinguish a linked but unknown travel action from a blocked entry and prepared offer.

    Args:
        monkeypatch: Replace external resources with deterministic numeric evidence.
    """
    catalog = {
        1: (False, {"NextMisID0": 2}, (3, 3)),
        2: (False, {}, (3, 7)),
        3: (False, {}, (3, 3)),
        4: (False, {}, (3, 3)),
    }
    goals = {2: Goal(kind="change_scene", pay="x", ids=[2]), 3: Goal(kind="speak", pay="x", ids=[3])}
    records = {
        2: {
            "goal": "change_scene",
            "reason": "other_mechanic",
            "offer": None,
            "dependency": {
                "source": "automatic",
                "parents": [1],
                "fields": {"automatic_from": [{"mission_id": 1, "column": "NextMisID0"}]},
                "blocked": None,
            },
        },
        3: {
            "goal": "speak",
            "reason": "pending_parent",
            "offer": {},
            "dependency": {"source": "direct", "parents": [2], "fields": {}, "blocked": None},
        },
    }
    package = Package(SimpleNamespace(cultivation_fallback={}), goals, set(), set(), {2, 3}, records)
    monkeypatch.setattr(evidence, "read_mission_links", lambda root: catalog)
    monkeypatch.setattr(evidence, "review_contacts", lambda root, ids, **kwargs: {3: {"target": 98}})
    monkeypatch.setattr(
        evidence,
        "localized_rows",
        lambda root, table, ids, columns, **kwargs: {key: {name: "-1" for name in columns} for key in ids},
    )
    monkeypatch.setattr(
        evidence, "locate_mission_destinations", lambda root, ids, **kwargs: {2: {"destination_scene": 9}}
    )
    result = evidence.collect_evidence(package, Path("unused"))
    assert list(result) == [2, 3]
    assert result[2]["entry"]["slot"] == "NextMisID0"
    assert result[2]["entry"]["configured_parents"] == [1]
    assert result[2]["objective"]["destination"] == {"destination_scene": 9}
    assert result[2]["checks"][:2] == [
        {"stage": "dependency", "result": "linked", "reason": None},
        {"stage": "action", "result": "unknown", "reason": "other_mechanic"},
    ]
    assert result[3]["checks"][:2] == [
        {"stage": "dependency", "result": "blocked", "reason": "pending_parent"},
        {"stage": "action", "result": "prepared", "reason": None},
    ]
    assert all(row["checks"][-1] == {"stage": "execution", "result": "not_checked"} for row in result.values())
    assert result[3]["checks"][2]["result"] == "not_checked"
    assert result[3]["objective"]["contact"]["target"] == 98
    records[3]["dependency"]["blocked"] = "trigger"
    records[3].update(offer=None, reason="trigger")
    result = evidence.collect_evidence(package, Path("unused"))
    assert result[3]["checks"][1]["result"] == "unknown"
    records[3]["dependency"]["blocked"] = "choice_unverified"
    records[3]["reason"] = "choice_unverified"
    assert evidence.collect_evidence(package, Path("unused"))[3]["checks"][1]["result"] == "not_checked"


def test_review_orders_action_evidence_by_its_original_step(monkeypatch):
    """Keep the original order and never promote an unresolved dialogue or action."""
    catalog = {
        1: (False, {"NextMisID0": 55}, (3, 3)),
        55: (True, {"NextMisID0": 15}, (3, 14)),
        15: (True, {"NextMisID0": 9}, (3, 14)),
        9: (False, {}, (3, 3)),
    }
    goal = Goal(kind="read_message", pay="brief", ids=[9])
    row = {
        "goal": "read_message",
        "reason": "letter_unverified",
        "offer": None,
        "dependency": {
            "source": "client_steps",
            "parents": [1],
            "fields": {"client_steps": [55, 15]},
            "blocked": "client_condition",
        },
    }
    package = Package(SimpleNamespace(cultivation_fallback={}), {9: goal}, set(), set(), {9}, {9: row})
    monkeypatch.setattr(evidence, "read_mission_links", lambda root: catalog)
    monkeypatch.setattr(evidence, "localized_rows", lambda *a, **kw: {9: {"LogicID0": "55"}})
    monkeypatch.setattr(
        evidence, "review_actions", lambda root, ids, **kw: {k: {"status": "blocked"} for k in sorted(ids)}
    )
    monkeypatch.setattr(evidence, "read_letter_sources", lambda *a, **kw: {9: {"reason": "unsupported_shape"}})
    record = evidence.collect_evidence(package, Path("unused"))[9]
    assert [a["step"] for a in record["entry"]["actions"]] == [55, 15]
    assert record["objective"]["letter"]["reason"] == "unsupported_shape"
    assert record["checks"][-1]["result"] == "not_checked"
