"""Check source-bound client admission plans without granting rewards."""

import pytest
from compile_quest_access import GatePolicy, compile_gate
from test_compile_quest_access import inputs as inputs


@pytest.mark.parametrize(
    "or_refs,and_refs,not_refs,extra,expected",
    [
        ([17], [13], [14], {}, True),
        ([17, 11], [13], [14], {}, False),
        ([17], [17], [14], {}, False),
        ([17], [13], [17], {}, False),
        ([17], [13], [14], {"m_IsLoop": 1}, False),
        ([17], [13], [14], {"m_LowLevel": -1}, False),
        ([17], [13], [14], {"m_LogicID": 3}, False),
    ],
)
def test_defer_only_singleton_client_or_with_no_other_unknown_conditions(
    inputs, or_refs, and_refs, not_refs, extra, expected
):
    """Preserve restrictions, keep receipt plans out of ordinary activation."""
    inputs["limit"].update(m_PreMisIDOr=or_refs, m_PreMisIDAnd=and_refs, m_PreMisIDNot=not_refs, **extra)
    ordinary = compile_gate(**inputs)
    record = compile_gate(**inputs, receipt_step=17)
    assert "access" not in record and "tests" not in record
    assert "client_required" in record["blocked"]
    if expected:
        assert record["receipt_access"] == {
            "min_level": 12,
            "professions": [0, 2],
            "all_of": [13],
            "excluded": [14],
        }
    else:
        assert "receipt_access" not in record
    assert "receipt_access" not in ordinary


def test_receipt_plan_does_not_replace_explicit_server_alternative(inputs):
    """Leave a mixed OR under the existing explicit server-subset policy."""
    inputs["limit"]["m_PreMisIDOr"] = [17, 11]
    inputs["policy"] = GatePolicy(allow_server_subset=True)
    record = compile_gate(**inputs, receipt_step=17)
    assert record["access"]["any_of"] == [11]
    assert "receipt_access" not in record


def test_deferred_client_requires_matching_current_source(inputs):
    """Receipt decomposition still requires the exact source reference and client ID."""
    inputs["limit"]["m_PreMisIDOr"] = [17]
    assert "receipt_access" not in compile_gate(**inputs, receipt_step=18)
    inputs["row"]["LogicID0"] = 322
    record = compile_gate(**inputs, receipt_step=17)
    assert record["blocked"] == ["source_mismatch"]
    assert "receipt_access" not in record
