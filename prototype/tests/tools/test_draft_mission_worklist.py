"""Generate author checklists using only synthetic numeric-reference metadata."""

import csv
import io
import json
import tomllib
from copy import deepcopy

import pytest
from draft_mission_worklist import draft_worklist, main

EMPTY_GROUPS = {"ambiguous_limit_ids": [], "reused_bonus_ids": []}
LIMIT_GROUP = {"limit_id": 41, "selected_mission_ids": [105, 101], "catalog_matches": 4}
BONUS_GROUP = {"bonus_id": 43, "selected_mission_ids": [105], "catalog_matches": 2}
REPORT = {
    "server_missing": 8,
    "selected": 4,
    "admission": "unverified",
    "missions": [
        {
            "mission_id": 105,
            "mis_type": 2,
            "logic_type": 3,
            "possible_mode": "manual",
            "references": {"limit_id": 41, "logic_id": 42, "bonus_id": 43},
        },
        {
            "mission_id": 101,
            "mis_type": None,
            "logic_type": None,
            "possible_mode": "unknown_type",
            "references": {"limit_id": 41, "logic_id": 52, "bonus_id": None},
        },
        {"mission_id": 103, "references": None},
        {"mission_id": 107, "references": {"limit_id": True, "logic_id": -1, "bonus_id": "63"}},
    ],
    "reference_summary": {"ambiguous_limit_ids": [LIMIT_GROUP], "reused_bonus_ids": [BONUS_GROUP]},
}


def test_worklist_classifies_reference_values_without_assignment():
    """Keep source order, distinguish missing data, and never choose a template."""
    source = deepcopy(REPORT)
    result = draft_worklist(source)
    assert source == REPORT
    assert result["selected"] == 4
    assert result["reference_counts"] == {"complete": 1, "incomplete": 1, "missing_row": 1, "invalid": 1}
    assert result["shared_reference_counts"] == {
        "ambiguous_limit_entries": 2,
        "shared_bonus_entries": 1,
        "ambiguous_or_shared_entries": 2,
    }
    complete, incomplete, missing, invalid = result["entries"]
    assert [entry["mission_id"] for entry in result["entries"]] == [105, 101, 103, 107]
    assert complete == {
        "mission_id": 105,
        "mis_type": 2,
        "logic_type": 3,
        "possible_mode": "manual",
        "limit_id": 41,
        "limit_id_status": "present",
        "logic_id": 42,
        "logic_id_status": "present",
        "bonus_id": 43,
        "bonus_id_status": "present",
        "reference_state": "complete",
        "limit_catalog_matches": 4,
        "bonus_catalog_matches": 2,
        "template": None,
        "parameters": None,
    }
    assert incomplete["reference_state"] == "incomplete" and incomplete["logic_id"] == 52
    assert incomplete["limit_id_status"] == "present" and incomplete["bonus_id_status"] == "missing"
    assert incomplete["possible_mode"] == "unknown_type"
    assert incomplete["limit_catalog_matches"] == 4 and incomplete["bonus_catalog_matches"] is None
    assert missing["reference_state"] == "missing_row"
    assert invalid["reference_state"] == "invalid"
    for entry in (missing, invalid):
        assert entry["limit_catalog_matches"] is entry["bonus_catalog_matches"] is None
    for field in ("limit_id", "logic_id", "bonus_id"):
        assert missing[field] is invalid[field] is None
        assert missing[field + "_status"] == "missing"
        assert invalid[field + "_status"] == "invalid"
    assert all(entry["template"] is None and entry["parameters"] is None for entry in result["entries"])


@pytest.mark.parametrize("value", [True, 0, -1, "63", 1.0, {}])
def test_invalid_reference_does_not_discard_present_ids(value):
    """Classify an invalid field while retaining other positive reference IDs.

    Args:
        value: Malformed numeric reference value.
    """
    row = REPORT["missions"][0] | {"references": {"limit_id": value, "logic_id": 42, "bonus_id": 43}}
    (entry,) = draft_worklist(REPORT | {"selected": 1, "missions": [row], "reference_summary": EMPTY_GROUPS})["entries"]
    assert entry["reference_state"] == "invalid"
    assert entry["limit_id"] is None and entry["limit_id_status"] == "invalid"
    assert entry["logic_id"] == 42 and entry["bonus_id"] == 43
    assert entry["limit_catalog_matches"] is None and entry["bonus_catalog_matches"] == 1


@pytest.mark.parametrize("output_format", ["json", "csv"])
def test_cli_outputs_review_fields(tmp_path, capsys, output_format):
    """Expose the same IDs and empty selection fields in both supported formats.

    Args:
        tmp_path: Disposable numeric report path.
        capsys: Capture the worklist output.
        output_format: Selected serialization format.
    """
    path = tmp_path / "references.json"
    path.write_text(json.dumps(REPORT), encoding="utf-8")
    main(["--report", str(path), "--format", output_format])
    output = capsys.readouterr().out
    if output_format == "json":
        assert json.loads(output) == draft_worklist(REPORT)
    else:
        rows = list(csv.DictReader(io.StringIO(output)))
        expected = draft_worklist(REPORT)["entries"]
        assert rows == [
            {key: "" if value is None else str(value) for key, value in entry.items()} for entry in expected
        ]
    assert json.loads(path.read_text(encoding="utf-8")) == REPORT


@pytest.mark.parametrize(
    "change",
    [
        {"reference_summary": None},
        {"selected": 5},
        {"missions": [{"mission_id": True, "references": None}] * 4},
        {"missions": [REPORT["missions"][0]] * 4},
        {"missions": [{"mission_id": 105}] * 4},
        {"missions": [{"mission_id": 105, "references": {"limit_id": 41}}] * 4},
    ],
)
def test_reject_invalid_report_structure(change):
    """Reject non-reference reports and ambiguous mission rows.

    Args:
        change: Malformed metadata replacing one top-level field.
    """
    with pytest.raises(ValueError):
        draft_worklist(REPORT | change)


@pytest.mark.parametrize(
    "change",
    [
        {"ambiguous_limit_ids": None},
        {"ambiguous_limit_ids": []},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"selected_mission_ids": [105]}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"selected_mission_ids": [105, 999]}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"selected_mission_ids": [105, 105]}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"limit_id": 42}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"catalog_matches": 1}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP | {"catalog_matches": True}]},
        {"ambiguous_limit_ids": [LIMIT_GROUP, LIMIT_GROUP]},
        {"reused_bonus_ids": [BONUS_GROUP | {"selected_mission_ids": [101]}]},
    ],
)
def test_reject_inconsistent_reference_summary(change):
    """Reject wrong or incomplete selected memberships in reported shared groups.

    Args:
        change: Malformed shared-reference groups replacing part of the summary.
    """
    summary = REPORT["reference_summary"] | change
    with pytest.raises(ValueError, match="reference group"):
        draft_worklist(REPORT | {"reference_summary": summary})


def test_empty_report_has_a_header_and_no_default_assignments(tmp_path, capsys):
    """Keep an empty selection usable in the CSV editor.

    Args:
        tmp_path: Disposable numeric report path.
        capsys: Capture the worklist output.
    """
    report = REPORT | {"selected": 0, "missions": [], "reference_summary": EMPTY_GROUPS}
    assert draft_worklist(report)["entries"] == []
    path = tmp_path / "empty.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    main(["--report", str(path), "--format", "csv"])
    reader = csv.DictReader(io.StringIO(capsys.readouterr().out))
    assert list(reader) == []
    assert {"template", "parameters"} <= set(reader.fieldnames)


MISSING_SUMMARY = {
    "missing_reference_rows": [103],
    "missing_ids": {"limit_id": [], "logic_id": [], "bonus_id": [101]},
}


def test_missing_reference_summary_matches_normalized_rows():
    """Accept an exact missing-reference summary without changing the worklist."""
    summary = REPORT["reference_summary"] | MISSING_SUMMARY
    assert draft_worklist(REPORT | {"reference_summary": summary}) == draft_worklist(REPORT)


@pytest.mark.parametrize(
    "change",
    [
        {"missing_reference_rows": []},
        {"missing_reference_rows": [103, 103]},
        {"missing_reference_rows": [True]},
        {"missing_ids": {"limit_id": [], "logic_id": [], "bonus_id": [101, 105]}},
        {"missing_ids": {"limit_id": [], "logic_id": [], "bonus_id": []}},
        {"missing_ids": {"limit_id": [], "logic_id": []}},
        {"missing_ids": None},
    ],
)
def test_missing_reference_summary_rejects_mismatched_lists(change):
    """Reject missing-reference metadata that contradicts or obscures the actual rows."""
    summary = REPORT["reference_summary"] | MISSING_SUMMARY | change
    with pytest.raises(ValueError, match="missing reference"):
        draft_worklist(REPORT | {"reference_summary": summary})


def test_cli_rejects_duplicate_raw_json_fields(tmp_path, capsys):
    """Reject an ambiguous row even if its final duplicate key matches the report."""
    path = tmp_path / "duplicate.json"
    text = json.dumps(REPORT).replace('"mission_id": 105', '"mission_id": 106, "mission_id": 105', 1)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["--report", str(path)])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_toml_worklist_preserves_numeric_diagnostics_and_empty_choices(tmp_path, capsys):
    """Produce a commented review document without inventing TOML null values."""
    path = tmp_path / "references.json"
    path.write_text(json.dumps(REPORT), encoding="utf-8")
    main(["--report", str(path), "--format", "toml"])
    source = capsys.readouterr().out
    assert source.startswith("#")
    parsed = tomllib.loads(source)
    expected = draft_worklist(REPORT)
    assert parsed["selected"] == expected["selected"]
    assert parsed["reference_counts"] == expected["reference_counts"]
    assert parsed["shared_reference_counts"] == expected["shared_reference_counts"]
    assert parsed["entries"] == [
        {key: value for key, value in entry.items() if value is not None} | {"template": "", "parameters": {}}
        for entry in expected["entries"]
    ]


def test_empty_toml_worklist_is_still_reviewable(tmp_path, capsys):
    """Represent an empty selection as an explicit empty array."""
    report = REPORT | {"selected": 0, "missions": [], "reference_summary": EMPTY_GROUPS}
    path = tmp_path / "references.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    main(["--report", str(path), "--format", "toml"])
    assert tomllib.loads(capsys.readouterr().out)["entries"] == []


def test_grouped_toml_review_keeps_explicit_ids_and_omits_template_choices(tmp_path, capsys):
    """Group diagnostic types for author review without assigning their meaning."""
    first = REPORT["missions"][0]
    second = first | {
        "mission_id": 108,
        "references": {"limit_id": 84, "logic_id": 85, "bonus_id": 86},
    }
    report = REPORT | {
        "selected": 2,
        "server_missing": 2,
        "missions": [first, second],
        "reference_summary": EMPTY_GROUPS,
    }
    path = tmp_path / "references.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    main(["--report", str(path), "--format", "toml", "--grouped"])
    result = tomllib.loads(capsys.readouterr().out)
    assert result["selected"] == 2
    assert "entries" not in result
    assert result["groups"] == [
        {
            "mis_type": 2,
            "logic_type": 3,
            "possible_mode": "manual",
            "mission_ids": [105, 108],
            "incomplete_references": 0,
            "ambiguous_limit_entries": 0,
            "shared_bonus_entries": 0,
            "template": "",
            "parameters": {},
        }
    ]
