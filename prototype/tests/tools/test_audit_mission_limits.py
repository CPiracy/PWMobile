import pytest
from audit_mission_limits import compare_base, limit_fields, parent_relation, summarize


@pytest.mark.parametrize(
    "embedded, mounted, mismatch",
    [
        ([3, -1, 5], {"LogicID0": 3, "LogicID1": -1, "LogicID2": 5}, set()),
        ([3, -1, 5], {"LogicID0": 3, "LogicID1": 5, "LogicID2": -1}, {"LogicID"}),
    ],
)
def test_exact_reference_positions(embedded, mounted, mismatch):
    """Preserve reference slots even when the nonempty IDs are identical."""
    assert compare_base({"m_LogicID": embedded}, mounted, {}) == mismatch


def test_zero_admission_selectors_are_constraints():
    """Keep the zero career and race values and split OR, AND and NOT."""
    row = {
        "m_Id": 1,
        "m_LowLevel": 1,
        "m_IsLoop": 0,
        "m_ProfessionID": 0,
        "m_RaceID": 0,
        "m_Camp": -1,
        "m_PreMisIDOr": [4, -1],
        "m_PreMisIDAnd": [5],
        "m_PreMisIDNot": [7],
    }
    assert limit_fields(row) == {
        "ProfessionID": 0,
        "RaceID": 0,
        "PreMisIDOr": [4],
        "PreMisIDAnd": [5],
        "PreMisIDNot": [7],
    }
    assert parent_relation({4}, {4, 5}) == "limit_adds_parents"
    assert parent_relation(set(), {4}) == "hidden_parents"


def test_compare_authored_reward_by_bonus_reference(monkeypatch):
    """Compare a shared bonus by its own identifier even when a mission has another ID."""
    monkeypatch.setattr("audit_mission_limits.fixed_rewards", lambda key, row: {"experience": row["m_Exp"]})
    base = {"m_Id": 10, "m_LimitID": 8, "m_BonusID": 32, "m_LogicID": [44]}
    row = {"LimitID": 8, "BonusID": 32, "LogicID0": 44}
    rule = {"limit_id": 8, "bonus_id": 32, "logic_id": 44}
    result = summarize(
        {10},
        {10: base},
        {8: {}},
        {32: {"m_Exp": 3}},
        {10: row},
        {10: (False, {}, (3, 3))},
        {10: {}},
        {10: rule},
        {10: {"experience": 3}, 32: {"experience": 7}},
    )
    assert result["fixed_reward_author_differences"] == {"experience": 1}
    assert result["counts"]["authored_rule_references_exact"] == 1
