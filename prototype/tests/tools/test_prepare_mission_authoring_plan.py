"""Convert reviewed worklists into explicit plans without selecting templates automatically."""

import csv
import json
import tomllib

import pytest
import tomlkit
from prepare_mission_authoring_plan import main, prepare_plan

TEMPLATES = {
    "wait": {"rule": {"action": {"countdown_seconds": 4}}, "reward": {"experience": 2, "silver": 1}},
    "finish": {"rule": {"action": {"complete_on_accept": True}}, "reward": {"experience": 1, "silver": 0}},
}
ENTRIES = [
    {"mission_id": 101, "template": None, "parameters": None},
    {"mission_id": 102, "template": "wait", "parameters": {"reward_overrides": {"silver": 5}}},
    {"mission_id": 103, "template": "finish", "parameters": None},
]


@pytest.mark.parametrize("output_format", ["json", "csv"])
def test_reviewed_worklist_writes_only_explicit_assignments(tmp_path, capsys, output_format):
    """Retain the choices entered by an author and omit unreviewed rows."""
    path = tmp_path / ("review." + output_format)
    if output_format == "json":
        path.write_text(json.dumps({"selected": 3, "entries": ENTRIES}))
    else:
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=("mission_id", "template", "parameters"))
            writer.writeheader()
            for row in ENTRIES:
                writer.writerow(row | {"parameters": json.dumps(row["parameters"]) if row["parameters"] else ""})
    templates = tmp_path / "templates.json"
    templates.write_text(json.dumps(TEMPLATES))
    before = path.read_bytes()
    main(["--worklist", str(path), "--templates", str(templates)])
    assert path.read_bytes() == before
    assert json.loads(capsys.readouterr().out) == {
        "templates": TEMPLATES,
        "assignments": [
            {"template": "wait", "mission_ids": [102], "reward_overrides": {"silver": 5}},
            {"template": "finish", "mission_ids": [103]},
        ],
    }


@pytest.mark.parametrize(
    ("entries", "error"),
    [
        ([ENTRIES[0]], "No reviewed assignments"),
        ([ENTRIES[0], ENTRIES[0], ENTRIES[1]], "Duplicate mission ID"),
        ([ENTRIES[1] | {"mission_id": True}], "positive mission ID"),
        ([ENTRIES[1] | {"template": "unlisted"}], "Unknown template"),
        ([ENTRIES[0] | {"parameters": {"reward_overrides": {"silver": 4}}}], "Parameters without a template"),
        ([ENTRIES[1] | {"parameters": {"mission_ids": [999]}}], "Invalid parameters"),
        ([ENTRIES[1] | {"parameters": 1}], "Invalid parameters"),
    ],
)
def test_invalid_reviewed_worklist_is_rejected(entries, error):
    """Reject ambiguous choices, unrecognized templates and orphan parameters."""
    with pytest.raises(ValueError, match=error):
        prepare_plan(entries, TEMPLATES)


@pytest.mark.parametrize(
    "contents",
    [
        "mission_id,template,parameters,template\n102,wait,,wait\n",
        "mission_id,template,parameters\n102,wait\n",
        'mission_id,template,parameters\n102,wait,"{""reward_overrides"":{},""reward_overrides"":{}}"\n',
    ],
)
def test_invalid_csv_review_has_no_partial_output(tmp_path, capsys, contents):
    """Reject malformed spreadsheet rows and duplicate override keys."""
    path = tmp_path / "review.csv"
    path.write_text(contents)
    templates = tmp_path / "templates.json"
    templates.write_text(json.dumps(TEMPLATES))
    with pytest.raises(SystemExit) as error:
        main(["--worklist", str(path), "--templates", str(templates)])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_commented_toml_worklist_and_templates_emit_toml_plan(tmp_path, capsys):
    """Keep author selections and overrides while leaving an unreviewed row empty."""
    path = tmp_path / "review.toml"
    path.write_text(
        """# Own review
selected = 3

[[entries]]
mission_id = 101
template = ""
parameters = {}

[[entries]]
mission_id = 102
template = "wait"
parameters = {reward_overrides = {silver = 5}}

[[entries]]
mission_id = 103
template = "finish"
parameters = {}
""",
        encoding="utf-8",
    )
    templates = tmp_path / "templates.toml"
    templates.write_text(
        """# Independent authored values
[templates.wait.rule]
action = {countdown_seconds = 4}
[templates.wait.reward]
experience = 2
silver = 1

[templates.finish.rule]
action = {complete_on_accept = true}
[templates.finish.reward]
experience = 1
silver = 0
""",
        encoding="utf-8",
    )
    before = path.read_bytes(), templates.read_bytes()
    main(["--worklist", str(path), "--templates", str(templates), "--format", "toml"])
    result = capsys.readouterr().out
    assert result.startswith("#")
    assert (path.read_bytes(), templates.read_bytes()) == before
    assert tomllib.loads(result) == {
        "templates": TEMPLATES,
        "assignments": [
            {"template": "wait", "mission_ids": [102], "reward_overrides": {"silver": 5}},
            {"template": "finish", "mission_ids": [103]},
        ],
    }


def test_toml_plan_rejects_an_explicit_null_override(tmp_path, capsys):
    """Do not silently remove an override that TOML cannot represent."""
    review = tmp_path / "review.json"
    entry = ENTRIES[1] | {"parameters": {"rule_overrides": {"script_id": None}}}
    review.write_text(json.dumps({"selected": 1, "entries": [entry]}))
    templates = tmp_path / "templates.json"
    templates.write_text(json.dumps(TEMPLATES))
    with pytest.raises(SystemExit) as error:
        main(["--worklist", str(review), "--templates", str(templates), "--format", "toml"])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_grouped_toml_worklist_requires_an_explicit_author_choice(tmp_path, capsys):
    """Keep mission IDs selected by the author in the generated assignment."""
    path = tmp_path / "groups.toml"
    path.write_text(
        """selected = 3

[[groups]]
mission_ids = [101, 102]
template = "wait"
parameters = {reward_overrides = {silver = 5}}

[[groups]]
mission_ids = [103]
template = ""
parameters = {}
""",
        encoding="utf-8",
    )
    templates = tmp_path / "templates.json"
    templates.write_text(json.dumps(TEMPLATES))
    main(["--worklist", str(path), "--templates", str(templates), "--format", "toml"])
    assert tomllib.loads(capsys.readouterr().out)["assignments"] == [
        {"mission_ids": [101, 102], "template": "wait", "reward_overrides": {"silver": 5}}
    ]


def test_grouped_review_rejects_repeated_mission_across_groups():
    """Reject ambiguous membership even when one group has no selected template."""
    entries = [
        {"mission_ids": [101, 102], "template": "wait", "parameters": {}},
        {"mission_ids": [102, 103], "template": "", "parameters": {}},
    ]
    with pytest.raises(ValueError, match="Duplicate mission ID 102"):
        prepare_plan(entries, TEMPLATES)


@pytest.mark.parametrize("document_format", ["json", "toml"])
@pytest.mark.parametrize(
    ("collection", "selected", "identities", "diagnostic"),
    [
        ("entries", 1, [{"mission_ids": [101, 102]}], "Invalid reviewed worklist"),
        ("entries", 1, [{"mission_id": 101, "mission_ids": [102]}], "Invalid reviewed worklist"),
        ("groups", 1, [{"mission_id": 101, "mission_ids": [102]}], "Invalid reviewed grouped worklist"),
        ("groups", 1, [{"mission_id": 101}], "Invalid reviewed grouped worklist"),
        ("groups", 1, [{"mission_ids": []}, {"mission_ids": [101]}], "Invalid reviewed grouped worklist"),
        ("groups", 1, [{"mission_ids": [101, 102]}], "Invalid reviewed grouped worklist"),
        ("groups", 2, [{"mission_ids": [101]}, {"mission_ids": [101]}], "Duplicate mission ID 101"),
    ],
)
def test_structured_review_rejects_mixed_identity_shapes_and_counts(
    tmp_path, capsys, document_format, collection, selected, identities, diagnostic
):
    """Keep the declared count tied to the exact identity shape of each collection.

    Args:
        tmp_path: Disposable directory for a reviewed worklist and its templates.
        capsys: Capture the CLI diagnostics and ensure no plan is produced.
        document_format: Structured JSON or commented TOML input.
        collection: Individual entries or explicit groups.
        selected: Declared number of reviewed mission IDs.
        identities: Candidate individual or grouped identity fields.
        diagnostic: Expected rejection reason.
    """
    path = tmp_path / f"review.{document_format}"
    rows = [identity | {"template": "finish", "parameters": {}} for identity in identities]
    document = {"selected": selected, collection: rows}
    path.write_text(tomlkit.dumps(document) if document_format == "toml" else json.dumps(document))
    templates = tmp_path / "templates.json"
    templates.write_text(json.dumps(TEMPLATES))
    with pytest.raises(SystemExit) as failure:
        main(["--worklist", str(path), "--templates", str(templates)])
    assert failure.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert diagnostic in captured.err


@pytest.mark.parametrize("output_format", ["json", "toml"])
@pytest.mark.parametrize("source", ["template", "override"])
@pytest.mark.parametrize("column", ["2026-01-01", "21:04:05", "2026-01-01T21:04:05Z", '"2026-01-01"'])
def test_prepare_plan_preserves_or_rejects_toml_native_values(tmp_path, capsys, output_format, source, column):
    """Reject date and time objects without converting them into authored strings.

    Args:
        tmp_path: Disposable directory for the reviewed worklist and template library.
        capsys: Capture the CLI result or rejection.
        output_format: Requested JSON or TOML plan representation.
        source: Template field or explicit rule override containing the value.
        column: Native TOML date/time literal or a deliberately quoted string.
    """
    branch = f"branch = {{column = {column}, profession = 1}}"
    path = tmp_path / "review.toml"
    parameters = "{}" if source == "template" else f"{{rule_overrides = {{{branch}}}}}"
    path.write_text(f'selected = 1\n[[entries]]\nmission_id = 101\ntemplate = "finish"\nparameters = {parameters}\n')
    templates = tmp_path / "templates.toml"
    templates.write_text(
        "[templates.finish.rule]\naction = {complete_on_accept = true}\n"
        + (branch + "\n" if source == "template" else "")
        + "[templates.finish.reward]\nexperience = 1\nsilver = 0\n"
    )
    arguments = ["--worklist", str(path), "--templates", str(templates), "--format", output_format]
    if column.startswith('"'):
        main(arguments)
        captured = capsys.readouterr().out
        result = json.loads(captured) if output_format == "json" else tomllib.loads(captured)
        rule = (
            result["templates"]["finish"]["rule"]
            if source == "template"
            else result["assignments"][0]["rule_overrides"]
        )
        assert rule["branch"]["column"] == "2026-01-01"
    else:
        with pytest.raises(SystemExit) as failure:
            main(arguments)
        assert failure.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Invalid authored plan value" in captured.err
