"""Keep authored numeric limit references unambiguous and diagnosable."""

import json

import pytest

from pwm.config.mission_rules import load_continuations, read_mission_rules, select_mission_rules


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
@pytest.mark.parametrize("second_format", ["json", "toml"])
def test_rule_documents_keep_strict_numeric_identity(tmp_path, second_rule, error, second_format):
    """Reject duplicate or noninteger limits with the relevant input document.

    Args:
        tmp_path: Disposable directory for authored rule files.
        second_rule: Limit ID in the second document.
        error: Expected diagnostic, or None for distinct valid numeric IDs.
        second_format: Legacy JSON or commented TOML input alongside the first file.
    """
    first = tmp_path / "first.json"
    second = tmp_path / f"second.{second_format}"
    first.write_text(json.dumps([rule(93)]), encoding="utf-8")
    if second_format == "toml":
        second.write_text(
            f"# Local example\n[[rules]]\nlimit_id = {json.dumps(second_rule)}\nlogic_id = 701\n"
            "[rules.action]\ncomplete_on_accept = true\n",
            encoding="utf-8",
        )
    else:
        second.write_text(json.dumps([rule(second_rule)]), encoding="utf-8")
    if error is not None:
        with pytest.raises(ValueError, match=error.replace("second.json", second.name)):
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


def test_explicit_and_uniform_rules_keep_distinct_selectors(tmp_path):
    """Keep legacy limit keys and select an explicit subset of shared source rows.

    Args:
        tmp_path: Disposable directory for authored rule files.
    """
    path = tmp_path / "rules.json"
    path.write_text(json.dumps([rule(93) | {"mission_id": 11}, rule(94)]), encoding="utf-8")
    rules = read_mission_rules(path)
    assert list(rules) == [(93, 11), 94]
    rows = {
        11: {"LimitID": "093", "LogicID0": "701"},
        12: {"LimitID": "93", "LogicID0": "701"},
        13: {"LimitID": "94", "LogicID0": "701"},
    }
    assert select_mission_rules(rows, rules) == {11: rules[(93, 11)], 13: rules[94]}


@pytest.mark.parametrize(
    ("first_rule", "second_rule", "error"),
    [
        (rule(93) | {"mission_id": 11}, rule(93) | {"mission_id": 11}, "Duplicate authored mission selector 11"),
        (rule(93) | {"mission_id": 11}, rule(94) | {"mission_id": 11}, "Duplicate authored mission selector 11"),
        (rule(93), rule(93) | {"mission_id": 11}, "Overlapping authored mission limit 93"),
        (rule(93) | {"mission_id": 11}, rule(93), "Overlapping authored mission limit 93"),
    ],
)
def test_explicit_selectors_reject_duplicate_and_overlapping_documents(tmp_path, first_rule, second_rule, error):
    """Reject repeated selected missions or overlapping selectors across documents.

    Args:
        tmp_path: Disposable directory for authored rule files.
        first_rule: Rule in the first document.
        second_rule: Rule in the second document.
        error: Expected conflict diagnostic.
    """
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text(json.dumps([first_rule]), encoding="utf-8")
    second.write_text(json.dumps([second_rule]), encoding="utf-8")
    with pytest.raises(ValueError, match=rf"second.json.*{error}.*first.json"):
        read_mission_rules([first, second])


@pytest.mark.parametrize("mission_id", [0, -1, 8192, "11", 11.0, True])
def test_explicit_selector_uses_strict_mission_ids(tmp_path, mission_id):
    """Use the same bounded numeric identity as an authored quest.

    Args:
        tmp_path: Disposable directory for a rule file.
        mission_id: Invalid mission identifier.
    """
    path = tmp_path / "rules.json"
    path.write_text(json.dumps([rule(93) | {"mission_id": mission_id}]), encoding="utf-8")
    with pytest.raises(ValueError, match="mission_id"):
        read_mission_rules(path)


@pytest.mark.parametrize(
    ("selector", "configured", "error"),
    [
        ({"mission_id": 99}, (), "Missing authored mission selector 99"),
        ({"mission_id": 11, "limit_id": 94}, (), "Incompatible limit or logic reference.*11"),
        ({"mission_id": 11, "logic_id": 702}, (), "Incompatible limit or logic reference.*11"),
        ({"mission_id": 11}, (11,), "Already configured mission selector 11"),
    ],
)
def test_explicit_selectors_check_exact_source_references(tmp_path, selector, configured, error):
    """Refuse unknown, mismatched and already configured explicit source rows.

    Args:
        tmp_path: Disposable directory for a rule file.
        selector: Explicit selector fields to apply to the rule.
        configured: Previously resolved mission IDs.
        error: Expected source-row diagnostic.
    """
    path = tmp_path / "selected.json"
    path.write_text(json.dumps([rule(93) | selector]), encoding="utf-8")
    rows = {11: {"LimitID": "93", "LogicID0": "701"}, 12: {"LimitID": "93", "LogicID0": "702"}}
    with pytest.raises(ValueError, match=error):
        select_mission_rules(rows, read_mission_rules(path), configured)


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("actual_bonus", ["0903001", "903002", "0", "-1", None])
def test_expected_bonus_reference_matches_selected_row(tmp_path, explicit, actual_bonus):
    """Check a source reward reference even for a uniquely selected limit.

    Args:
        tmp_path: Disposable directory for a rule file.
        explicit: Whether the rule selects its exact mission ID.
        actual_bonus: Mounted bonus reference or a missing source field.
    """
    mission_id = 7001
    entry = rule(901001) | {"logic_id": 902001, "bonus_id": 903001}
    if explicit:
        entry["mission_id"] = mission_id
    path = tmp_path / "rule.json"
    path.write_text(json.dumps([entry]), encoding="utf-8")
    row = {"LimitID": "901001", "LogicID0": "902001"}
    if actual_bonus is not None:
        row["BonusID"] = actual_bonus
    rows = {mission_id: row}
    rules = read_mission_rules(path)
    if actual_bonus == "0903001":
        assert list(select_mission_rules(rows, rules)) == [mission_id]
    else:
        with pytest.raises(ValueError, match=r"Incompatible bonus reference.*7001.*903001"):
            select_mission_rules(rows, rules)
    del entry["bonus_id"]
    path.write_text(json.dumps([entry]), encoding="utf-8")
    assert list(select_mission_rules(rows, read_mission_rules(path))) == [mission_id]


@pytest.mark.parametrize("bonus_id", [0, -1, 2**31, "903001", 903001.0, True])
def test_expected_bonus_reference_requires_positive_integer(tmp_path, bonus_id):
    """Reject invalid expected bonus identifiers during rule document validation.

    Args:
        tmp_path: Disposable directory for a rule file.
        bonus_id: Invalid expected bonus reference.
    """
    path = tmp_path / "rule.json"
    path.write_text(json.dumps([rule(901001) | {"bonus_id": bonus_id}]), encoding="utf-8")
    with pytest.raises(ValueError, match="bonus_id"):
        read_mission_rules(path)


def test_expected_bonus_reference_cannot_use_fallback(tmp_path):
    """Keep positive fixed reward references mutually exclusive with inline rewards.

    Args:
        tmp_path: Disposable directory for a rule file.
    """
    path = tmp_path / "rule.json"
    entry = rule(901001) | {"bonus_id": 903001, "fallback_reward": {"experience": 2, "silver": 5}}
    path.write_text(json.dumps([entry]), encoding="utf-8")
    with pytest.raises(ValueError, match="bonus_id.*fallback_reward"):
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
