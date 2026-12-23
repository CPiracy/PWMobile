"""Review complete trade series separately from mission offers and economic assertions."""

from quest_batch_evidence import trade_evidence
from quest_draft_review import trade_facts


def test_series_includes_unpriced_final_step_and_keeps_route_unverified():
    """One exchange seed can recover a final objective classified in another family."""
    series = {
        101: {
            "reason": None,
            "activity": None,
            "source_price": None,
            "steps": [{"mission_id": 101, "next_mission_id": 102}, {"mission_id": 102, "next_mission_id": None}],
            "equivalent_roots": [101],
        }
    }
    result = trade_evidence(series, {101, 102})
    assert result[101]["root_mission_id"] == 101
    assert result[101]["pending_steps"] == [101, 102]
    assert result[101]["blockers"] == ["variant_selection", "source_price", "runtime_exchange", "route_availability"]
    assert result[102] == {"root_mission_id": 101}
    facts = trade_facts(result[101])
    assert facts["steps"][-1] == {"mission_id": 102}
    assert "source_price" not in facts and "activity" not in facts
    assert trade_facts({"root_mission_id": 101}) is None
