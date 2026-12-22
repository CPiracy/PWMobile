"""Keep authored numeric limit references unambiguous and diagnosable."""

import json

import pytest

from pwm.config.mission_rules import load_continuations, read_mission_rules


def rule(limit_id):
    """Describe one synthetic authored rule.

    Args:
        limit_id: Identifier to validate as a strict positive integer.

    Returns:
        A rule document entry.
    """
    return {"limit_id": limit_id, "logic_id": 701, "action": {"complete_on_accept": True}}


@pytest.mark.parametrize(
    ("second_rule", "error"),
    [
        (94, None),
        (93, r"second.json.*Duplicate authored mission limit 93.*first.json"),
        ("093", r"(?s)second.json.*limit_id"),
        (93.0, r"(?s)second.json.*limit_id"),
    ],
)
def test_rule_documents_keep_strict_numeric_identity(tmp_path, second_rule, error):
    """Reject duplicate or noninteger limits with the relevant input document.

    Args:
        tmp_path: Disposable directory for authored rule files.
        second_rule: Limit ID in the second document.
        error: Expected diagnostic, or None for distinct valid numeric IDs.
    """
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_text(json.dumps([rule(93)]), encoding="utf-8")
    second.write_text(json.dumps([rule(second_rule)]), encoding="utf-8")
    if error is not None:
        with pytest.raises(ValueError, match=error):
            read_mission_rules([first, second])
        return
    assert list(read_mission_rules([first, second])) == [93, 94]


def test_duplicate_limit_in_one_document_reports_id(tmp_path):
    """Identify the conflicting limit even within one input file.

    Args:
        tmp_path: Disposable directory for one authored rule file.
    """
    path = tmp_path / "duplicate.json"
    path.write_text(json.dumps([rule(93), rule(93)]), encoding="utf-8")
    with pytest.raises(ValueError, match=r"duplicate.json.*Duplicate authored mission limit 93"):
        read_mission_rules(path)


def test_json_leading_zero_is_not_an_integer_alias(tmp_path):
    """Reject an invalid JSON integer with its source path before rule validation.

    Args:
        tmp_path: Disposable directory for a malformed JSON rule.
    """
    path = tmp_path / "invalid.json"
    path.write_text('[{"limit_id":093,"logic_id":701,"action":{"complete_on_accept":true}}]', encoding="utf-8")
    with pytest.raises(ValueError, match=r"invalid.json"):
        read_mission_rules(path)


def test_mounted_limit_aliases_report_collision_and_missing_rule(tmp_path):
    """Identify both a numeric collision and a missing limit despite equal row counts.

    Args:
        tmp_path: Disposable directory with synthetic rule and numeric catalog rows.
    """
    path = tmp_path / "rules.json"
    path.write_text(json.dumps([rule(93), rule(94)]), encoding="utf-8")
    rules = read_mission_rules(path)
    table = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    table.parent.mkdir(parents=True)
    table.write_text(
        "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\tLimitID\tBonusID\tScriptID\t"
        "AutoAccept\tAutoComit\tEventTriggerID\tIsCanAbandon\tLogicID0\tLogicID1\tLogicID2\n"
        "11\t0\t0\t2\t3\t93\t101\t-1\t0\t0\t-1\t0\t701\t-1\t-1\n"
        "12\t0\t0\t2\t3\t093\t102\t-1\t0\t0\t-1\t0\t701\t-1\t-1\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"missing limits \[94\].*ambiguous limits \{93: \[11, 12\]\}"):
        load_continuations(tmp_path, rules, {}, [], {})


@pytest.mark.parametrize(
    ("steps", "error"),
    [([12, 13], None), ([13, 12], None), ([12, 13, 13], "IDs must be distinct"), ([], "at least 1 item")],
)
def test_rule_documents_require_distinct_client_steps(tmp_path, steps, error):
    """Reject repeated client steps before resolving the authored route.

    Args:
        tmp_path: Disposable directory for an authored rule file.
        steps: Ordered synthetic client step IDs.
        error: Expected structural diagnostic, or None for a valid sequence.
    """
    source = tmp_path / "client-steps.json"
    source.write_text(json.dumps([rule(93) | {"client_steps": steps}]), encoding="utf-8")
    if error is None:
        assert read_mission_rules(source)[93].client_steps == steps
    else:
        with pytest.raises(ValueError, match=rf"(?s)client-steps.json.*client_steps.*{error}"):
            read_mission_rules(source)
