"""Compile only explicitly authored mission assignments using synthetic references."""

import json

import compile_authored_mission_rules as tool
import pytest

from pwm.config.mission_rules import read_mission_rules
from pwm.config.starter_missions import fixed_reward


@pytest.fixture
def report():
    """Provide an unverified synthetic reference report with one incomplete row."""
    return {
        "admission": "unverified",
        "missions": [
            {"mission_id": 101, "references": {"limit_id": 501, "logic_id": 701, "bonus_id": 901}},
            {"mission_id": 102, "references": {"limit_id": 502, "logic_id": 702, "bonus_id": 901}},
            {"mission_id": 103, "references": {"limit_id": 503, "logic_id": 703, "bonus_id": 902}},
            {"mission_id": 104, "references": None},
        ],
        "reference_summary": {"ambiguous_limit_ids": []},
    }


@pytest.fixture
def plan():
    """Provide explicit neutral templates, grouped assignments and overrides."""
    return {
        "templates": {
            "welcome": {"rule": {"action": {"complete_on_accept": True}}, "reward": {"experience": 7, "silver": 0}},
            "walk": {
                "rule": {"action": {"reach": {"point": "target", "radius": 0.5, "requires_interaction": False}}},
                "reward": {"experience": 5, "silver": 1},
            },
        },
        "assignments": [
            {"template": "welcome", "mission_ids": [102, 101]},
            {
                "template": "walk",
                "mission_ids": [103],
                "rule_overrides": {
                    "action": {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": False}}
                },
                "reward_overrides": {"silver": 3},
            },
        ],
    }


def test_cli_compiles_only_explicit_assignments(tmp_path, capsys, report, plan):
    """Validate grouped assignments, document order and reusable authored reward values.

    Args:
        tmp_path: Isolated directory for report, plan and validation output.
        capsys: Capture the sole JSON output document.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report_path = tmp_path / "report.json"
    plan_path = tmp_path / "plan.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    before = {path.name: path.read_bytes() for path in (report_path, plan_path)}
    tool.main(["--report", str(report_path), "--plan", str(plan_path)])
    result = json.loads(capsys.readouterr().out)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
    assert result["assigned_mission_ids"] == [102, 101, 103]
    assert result["unassigned_count"] == 1
    assert result["rules"] == [
        {"limit_id": 502, "logic_id": 702, "action": {"complete_on_accept": True}},
        {"limit_id": 501, "logic_id": 701, "action": {"complete_on_accept": True}},
        {
            "limit_id": 503,
            "logic_id": 703,
            "action": {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": False}},
        },
    ]
    assert result["fixed_rewards"] == {"901": {"experience": 7, "silver": 0}, "902": {"experience": 5, "silver": 3}}
    emitted = tmp_path / "rules.json"
    emitted.write_text(json.dumps(result["rules"]), encoding="utf-8")
    assert list(read_mission_rules(emitted)) == [502, 501, 503]
    assert fixed_reward(result["fixed_rewards"], {"BonusID": "901"}, 101) == {"experience": 7, "silver": 0}


def test_summary_blocks_limit_with_matches_outside_selection(report, plan):
    """Reject a limit marked ambiguous by the catalog-wide reference summary.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["reference_summary"]["ambiguous_limit_ids"] = [
        {"limit_id": 502, "catalog_matches": 3, "selected_mission_ids": [102]}
    ]
    with pytest.raises(ValueError, match="Ambiguous limit ID 502"):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize(
    ("mission_id", "references", "error"),
    [
        (103, {"limit_id": 502, "logic_id": 703, "bonus_id": 902}, "Ambiguous limit ID 502"),
        (104, None, "Missing positive references for mission 104"),
        (103, {"limit_id": 503, "logic_id": 703, "bonus_id": None}, "Missing positive references for mission 103"),
    ],
)
def test_incomplete_or_conflicting_report_refs(report, plan, mission_id, references, error):
    """Reject incomplete references or repeated limits among selected report rows.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        mission_id: Mission whose references are replaced.
        references: Replacement reference metadata.
        error: Expected diagnostic.
    """
    row = next(row for row in report["missions"] if row["mission_id"] == mission_id)
    row["references"] = references
    plan["assignments"][1]["mission_ids"] = [mission_id]
    with pytest.raises(ValueError, match=error):
        tool.compile_plan(report, plan)


def test_report_requires_reference_summary(report, plan):
    """Require the catalog-wide collision summary before compiling any assignment.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    del report["reference_summary"]
    with pytest.raises(ValueError, match="reference_summary"):
        tool.compile_plan(report, plan)


def test_report_rejects_duplicate_mission_rows(report, plan):
    """Require an unambiguous report row even if it is not assigned.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"].append(report["missions"][-1])
    with pytest.raises(ValueError, match="Duplicate mission ID 104 in reference report"):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize(
    ("assignments", "error"),
    [
        ([{"template": "walk", "mission_ids": [105]}], "Mission 105 is absent from the reference report"),
        (
            [{"template": "welcome", "mission_ids": [102]}, {"template": "walk", "mission_ids": [102]}],
            "Duplicate assignment for mission 102",
        ),
        ([{"template": "walk", "mission_ids": [103, 103]}], "IDs must be distinct"),
        (
            [
                {"template": "welcome", "mission_ids": [102]},
                {"template": "welcome", "mission_ids": [101], "reward_overrides": {"experience": 8}},
            ],
            "Conflicting fixed rewards for bonus ID 901",
        ),
        (
            [{"template": "welcome", "mission_ids": [101], "rule_overrides": {"limit_id": 777}}],
            "limit_id or logic_id",
        ),
        (
            [{"template": "welcome", "mission_ids": [101], "reward_overrides": {"unknown": 1}}],
            "Missing or invalid reward",
        ),
        (
            [
                {
                    "template": "welcome",
                    "mission_ids": [101],
                    "reward_overrides": {"items": [{"item_id": 1, "quantity": 0}]},
                }
            ],
            "Mission items require positive",
        ),
        ([{"template": "missing", "mission_ids": [101]}], "Unknown template"),
    ],
)
def test_invalid_assignments_never_emit_rules(report, plan, assignments, error):
    """Reject conflicting, ambiguous or invalid explicit assignments.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        assignments: Replacement assignment groups.
        error: Expected diagnostic.
    """
    plan["assignments"] = assignments
    with pytest.raises(ValueError, match=error):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize(
    ("template", "error"),
    [
        (
            {"rule": {"action": {"complete_on_accept": False}}, "reward": {"experience": 7, "silver": 0}},
            "complete_on_accept",
        ),
        (
            {"rule": {"action": {"complete_on_accept": True}}, "reward": {"experience": -1, "silver": 0}},
            "Invalid mission experience award",
        ),
    ],
)
def test_invalid_templates_never_emit_rules(report, plan, template, error):
    """Require structurally valid authored rules and fixed rewards.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        template: Replacement complete template.
        error: Expected diagnostic.
    """
    plan["templates"]["welcome"] = template
    with pytest.raises(ValueError, match=error):
        tool.compile_plan(report, plan)


def test_cli_error_writes_no_partial_document(tmp_path, capsys, report, plan):
    """Keep stdout empty if a later assignment cannot compile.

    Args:
        tmp_path: Disposable directory for the two input files.
        capsys: Capture the diagnostic CLI output.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"][2]["references"]["bonus_id"] = None
    report_path = tmp_path / "report.json"
    plan_path = tmp_path / "plan.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        tool.main(["--report", str(report_path), "--plan", str(plan_path)])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""
