"""Compile only explicitly authored mission assignments using synthetic references."""

import json
import tomllib
from pathlib import Path

import compile_authored_mission_rules as tool
import pytest
import tomlkit

from pwm.config.mission_rules import read_mission_rules, select_mission_rules
from pwm.config.starter_missions import fixed_reward, mission_documents


@pytest.fixture
def report():
    """Provide an unverified synthetic reference report with one incomplete row."""
    return {
        "admission": "unverified",
        "selected": 4,
        "missions": [
            {"mission_id": 101, "references": {"limit_id": 501, "logic_id": 701, "bonus_id": 901}},
            {"mission_id": 102, "references": {"limit_id": 502, "logic_id": 702, "bonus_id": 901}},
            {"mission_id": 103, "references": {"limit_id": 503, "logic_id": 703, "bonus_id": 902}},
            {"mission_id": 104, "references": None},
        ],
        "reference_summary": {
            "ambiguous_limit_ids": [],
            "reused_bonus_ids": [{"bonus_id": 901, "catalog_matches": 2, "selected_mission_ids": [101, 102]}],
        },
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
        {"limit_id": 502, "logic_id": 702, "mission_id": 102, "bonus_id": 901, "action": {"complete_on_accept": True}},
        {"limit_id": 501, "logic_id": 701, "mission_id": 101, "bonus_id": 901, "action": {"complete_on_accept": True}},
        {
            "limit_id": 503,
            "logic_id": 703,
            "mission_id": 103,
            "bonus_id": 902,
            "action": {"reach": {"point": "delivery", "radius": 0.5, "requires_interaction": False}},
        },
    ]
    assert result["fixed_rewards"] == {"901": {"experience": 7, "silver": 0}, "902": {"experience": 5, "silver": 3}}
    emitted = tmp_path / "rules.json"
    emitted.write_text(json.dumps(result["rules"]), encoding="utf-8")
    assert list(read_mission_rules(emitted)) == [(502, 102), (501, 101), (503, 103)]
    assert fixed_reward(result["fixed_rewards"], {"BonusID": "901"}, 101) == {"experience": 7, "silver": 0}


def test_summary_selects_limit_with_matches_outside_selection(report, plan):
    """Bind the explicit mission when a limit is shared beyond the current filter.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["reference_summary"]["ambiguous_limit_ids"] = [
        {"limit_id": 502, "catalog_matches": 3, "selected_mission_ids": [102]}
    ]
    result = tool.compile_plan(report, plan)
    assert result["rules"][0]["mission_id"] == 102
    assert result["rules"][0]["limit_id"] == 502
    assert result["rules"][0]["logic_id"] == 702
    assert [rule["mission_id"] for rule in result["rules"]] == [102, 101, 103]
    assert [rule["bonus_id"] for rule in result["rules"]] == [901, 901, 902]


@pytest.mark.parametrize(
    ("mission_id", "references", "error"),
    [
        (103, {"limit_id": 502, "logic_id": 703, "bonus_id": 902}, "Missing shared reference group for limit_id"),
        (104, None, "Missing positive references for mission 104"),
    ],
)
def test_incomplete_or_conflicting_report_refs(report, plan, mission_id, references, error):
    """Reject incomplete references or an inconsistent shared limit summary.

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
    report["selected"] += 1
    with pytest.raises(ValueError, match="Duplicate mission ID.*104"):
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
            "limit_id.*logic_id",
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
    """Reject conflicting or invalid explicit assignments.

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
            "experience",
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
    report["missions"][2]["references"]["logic_id"] = None
    report_path = tmp_path / "report.json"
    plan_path = tmp_path / "plan.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        tool.main(["--report", str(report_path), "--plan", str(plan_path)])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_explicit_missing_bonus_uses_inline_authored_reward(tmp_path, report, plan):
    """Emit a fallback only for an explicitly assigned mission with a null bonus reference.

    Args:
        tmp_path: Disposable directory for validating the emitted rules.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"][2]["references"]["bonus_id"] = None
    plan["assignments"][1]["reward_overrides"].update(
        {"skill_soul": 2, "items": [{"item_id": 77, "quantity": 1}], "title_id": 19}
    )
    result = tool.compile_plan(report, plan)
    assert result["assigned_mission_ids"] == [102, 101, 103]
    expected = {
        "experience": 5,
        "silver": 3,
        "skill_soul": 2,
        "items": [{"item_id": 77, "quantity": 1}],
        "title_id": 19,
    }
    assert result["rules"][2]["fallback_reward"] == expected
    assert result["rules"][2]["mission_id"] == 103
    assert "bonus_id" not in result["rules"][2]
    assert all("fallback_reward" not in rule for rule in result["rules"][:2])
    assert result["fixed_rewards"] == {"901": {"experience": 7, "silver": 0}}
    emitted = tmp_path / "rules.json"
    emitted.write_text(json.dumps(result["rules"]), encoding="utf-8")
    validated = read_mission_rules(emitted)
    assert validated[(503, 103)].fallback_reward.model_dump(exclude_none=True) == expected
    assert validated[(503, 103)].bonus_id is None
    assert validated[(501, 101)].fallback_reward is None
    assert validated[(501, 101)].bonus_id == 901


@pytest.mark.parametrize("value", [0, -1, "902", True, 902.0])
def test_malformed_nonnull_bonus_cannot_use_fallback(report, plan, value):
    """Reject malformed numeric metadata without substituting a fallback.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        value: Invalid non-null bonus reference.
    """
    report["missions"][2]["references"]["bonus_id"] = value
    with pytest.raises(ValueError, match="Invalid numeric reference for mission 103"):
        tool.compile_plan(report, plan)


def test_absent_bonus_key_is_not_an_explicit_null(report, plan):
    """Require all reference fields before compiling even a missing bonus.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    del report["missions"][2]["references"]["bonus_id"]
    with pytest.raises(ValueError, match="Invalid reference fields for mission 103"):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize("field", ["limit_id", "logic_id"])
def test_missing_required_reference_cannot_use_fallback(report, plan, field):
    """A null bonus still requires positive limit and logic references.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        field: Required reference whose value is missing.
    """
    report["missions"][2]["references"].update({field: None, "bonus_id": None})
    with pytest.raises(ValueError, match="Missing positive references for mission 103"):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize("in_template", [True, False])
def test_inline_reward_is_reserved_for_compiler(report, plan, in_template):
    """Disallow explicit Rule fallback fields in templates or overrides.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        in_template: Whether the reserved field is specified in a template.
    """
    if in_template:
        plan["templates"]["welcome"]["rule"]["fallback_reward"] = {"experience": 7, "silver": 0}
    else:
        plan["assignments"][0]["rule_overrides"] = {"fallback_reward": {"experience": 7, "silver": 0}}
    with pytest.raises(ValueError, match="fallback_reward"):
        tool.compile_plan(report, plan)


def test_missing_bonus_requires_complete_authored_reward(report, plan):
    """An explicitly missing bonus does not permit an incomplete reward template.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"][2]["references"]["bonus_id"] = None
    del plan["templates"]["walk"]["reward"]
    with pytest.raises(ValueError, match="reward"):
        tool.compile_plan(report, plan)


def test_report_selected_count_must_match_rows(report, plan):
    """Reject inconsistent selected counts before compiling authored assignments.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["selected"] -= 1
    with pytest.raises(ValueError, match="Invalid selected mission rows"):
        tool.compile_plan(report, plan)


def test_report_rejects_inconsistent_ambiguity_summary(report, plan):
    """Reject a catalogue-wide collision summary with incorrect selected members.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["reference_summary"]["ambiguous_limit_ids"] = [
        {"limit_id": 502, "catalog_matches": 3, "selected_mission_ids": [101]}
    ]
    with pytest.raises(ValueError, match="Inconsistent shared reference group for limit_id"):
        tool.compile_plan(report, plan)


def test_missing_bonus_only_plan_has_no_fixed_reward_key(report, plan):
    """Emit an inline reward without fabricating a numeric bonus reference.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"][2]["references"]["bonus_id"] = None
    plan["assignments"] = [plan["assignments"][1]]
    result = tool.compile_plan(report, plan)
    assert result["assigned_mission_ids"] == [103]
    assert result["unassigned_count"] == 3
    assert result["fixed_rewards"] == {}
    assert result["rules"][0]["fallback_reward"] == {"experience": 5, "silver": 3}
    assert result["rules"][0]["mission_id"] == 103
    assert "bonus_id" not in result["rules"][0]


@pytest.mark.parametrize("bonus_key", ["901", "0901"])
def test_existing_reward_keeps_rules_and_omits_matching_bonus(report, plan, bonus_key):
    """Reuse an explicitly authored reward without changing the generated rules.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        bonus_key: Positive decimal key in the existing document.
    """
    baseline = tool.compile_plan(report, plan)
    existing = {bonus_key: {"experience": 7, "silver": 0}}
    compiled = tool.compile_plan(report, plan, existing_rewards=existing)
    assert compiled == baseline | {"fixed_rewards": {"902": {"experience": 5, "silver": 3}}}
    assert existing == {bonus_key: {"experience": 7, "silver": 0}}


@pytest.mark.parametrize(
    ("existing", "error"),
    [
        ({"901": {"experience": 7, "silver": 1}}, "Conflicting existing fixed reward for bonus ID 901"),
        ({"901": {"experience": True, "silver": 0}}, "Invalid existing fixed reward for bonus ID 901"),
        ({"0": {"experience": 7, "silver": 0}}, "Invalid existing bonus ID"),
        ({"-1": {"experience": 7, "silver": 0}}, "Invalid existing bonus ID"),
        (
            {"0901": {"experience": 7, "silver": 0}, "901": {"experience": 7, "silver": 0}},
            "Duplicate existing bonus ID 901",
        ),
    ],
)
def test_invalid_existing_rewards_rejected(report, plan, existing, error):
    """Reject conflicting, malformed and ambiguous existing reward documents.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        existing: Decoded existing rewards.
        error: Expected diagnostic.
    """
    with pytest.raises(ValueError, match=error):
        tool.compile_plan(report, plan, existing_rewards=existing)


def test_cli_reuses_existing_rewards_from_multiple_documents(tmp_path, capsys, report, plan):
    """Read separate existing reward files and emit only new rules.

    Args:
        tmp_path: Disposable directory for report, plan and existing reward files.
        capsys: Capture the sole JSON output document.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report_path = tmp_path / "report.json"
    plan_path = tmp_path / "plan.json"
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    first.write_text(json.dumps({"901": {"experience": 7, "silver": 0}}), encoding="utf-8")
    second.write_text(json.dumps({"902": {"experience": 5, "silver": 3}}), encoding="utf-8")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    tool.main(
        [
            "--report",
            str(report_path),
            "--plan",
            str(plan_path),
            "--existing-rewards",
            str(first),
            "--existing-rewards",
            str(second),
        ]
    )
    compiled = json.loads(capsys.readouterr().out)
    assert compiled == tool.compile_plan(report, plan) | {"fixed_rewards": {}}
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize("repeat_file", [False, True])
def test_cli_rejects_duplicate_existing_reward_inputs(tmp_path, capsys, report, plan, repeat_file):
    """Reject repeated reward keys or repeated input files without partial output.

    Args:
        tmp_path: Disposable directory for the four input files.
        capsys: Capture the diagnostic CLI output.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        repeat_file: Whether to repeat the same source instead of its bonus reference.
    """
    report_path = tmp_path / "report.json"
    plan_path = tmp_path / "plan.json"
    first = tmp_path / "first.json"
    second = first if repeat_file else tmp_path / "second.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    if repeat_file:
        first.write_text("{}", encoding="utf-8")
    else:
        first.write_text(json.dumps({"901": {"experience": 7, "silver": 0}}), encoding="utf-8")
        second.write_text(json.dumps({"0901": {"experience": 7, "silver": 0}}), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        tool.main(
            [
                "--report",
                str(report_path),
                "--plan",
                str(plan_path),
                "--existing-rewards",
                str(first),
                "--existing-rewards",
                str(second),
            ]
        )
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert ("Duplicate existing reward document" if repeat_file else "Duplicate existing bonus ID 901") in captured.err


def test_existing_reward_cannot_replace_missing_author_values(report, plan):
    """Require an explicit authored template reward even when the bonus exists.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    del plan["templates"]["welcome"]["reward"]
    with pytest.raises(ValueError, match="reward"):
        tool.compile_plan(report, plan, existing_rewards={"901": {"experience": 7, "silver": 0}})


def test_explicit_assignments_select_shared_limit_rows(tmp_path, report, plan):
    """Compile exact selectors for two assigned rows and for an independently assigned subset.

    Args:
        tmp_path: Disposable directory for validating emitted selectors.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
    """
    report["missions"][2]["references"]["limit_id"] = 502
    report["reference_summary"]["ambiguous_limit_ids"] = [
        {"limit_id": 502, "catalog_matches": 2, "selected_mission_ids": [102, 103]}
    ]
    result = tool.compile_plan(report, plan)
    assert [(rule["limit_id"], rule["logic_id"], rule.get("mission_id")) for rule in result["rules"]] == [
        (502, 702, 102),
        (501, 701, 101),
        (502, 703, 103),
    ]
    assert result["assigned_mission_ids"] == [102, 101, 103]
    emitted = tmp_path / "rules.json"
    emitted.write_text(json.dumps(result["rules"]), encoding="utf-8")
    validated = read_mission_rules(emitted)
    assert list(validated) == [(502, 102), (501, 101), (502, 103)]
    rows = {
        101: {"LimitID": "501", "LogicID0": "701", "BonusID": "901"},
        102: {"LimitID": "502", "LogicID0": "702", "BonusID": "901"},
        103: {"LimitID": "502", "LogicID0": "703", "BonusID": "902"},
    }
    assert list(select_mission_rules(rows, validated)) == [101, 102, 103]

    plan["assignments"] = [{"template": "welcome", "mission_ids": [102]}]
    subset = tool.compile_plan(report, plan)
    assert subset["rules"] == [result["rules"][0]]
    assert subset["fixed_rewards"] == {"901": {"experience": 7, "silver": 0}}
    assert subset["assigned_mission_ids"] == [102]
    assert subset["unassigned_count"] == 3
    emitted.write_text(json.dumps(subset["rules"]), encoding="utf-8")
    assert list(select_mission_rules(rows, read_mission_rules(emitted))) == [102]


@pytest.mark.parametrize("in_template", [True, False])
@pytest.mark.parametrize("field", ["mission_id", "bonus_id"])
def test_reference_identity_is_reserved_for_compiler(report, plan, in_template, field):
    """Prevent a template or override from replacing the explicit assignment identity.

    Args:
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        in_template: Whether the reserved field is specified in a template.
        field: Compiler-controlled identity field.
    """
    if in_template:
        plan["templates"]["welcome"]["rule"][field] = 101
    else:
        plan["assignments"][0]["rule_overrides"] = {field: 101}
    with pytest.raises(ValueError, match=field):
        tool.compile_plan(report, plan)


@pytest.mark.parametrize(
    ("stale_rows", "error"),
    [
        ({105: {"LimitID": "501", "LogicID0": "701", "BonusID": "901"}}, "Missing authored mission selector 101"),
        (
            {
                101: {"LimitID": "509", "LogicID0": "709", "BonusID": "901"},
                105: {"LimitID": "501", "LogicID0": "701", "BonusID": "901"},
            },
            "Incompatible limit or logic reference for authored mission selector 101",
        ),
        (
            {101: {"LimitID": "501", "LogicID0": "701", "BonusID": "902"}},
            "Incompatible bonus reference for authored mission 101: expected 901",
        ),
    ],
)
def test_compiled_identity_rejects_stale_report(tmp_path, report, plan, stale_rows, error):
    """Reject a reassigned mission or bonus even when the previous rule and rewards still exist.

    Args:
        tmp_path: Disposable directory for validating emitted selectors.
        report: Synthetic mission reference report.
        plan: Explicit authoring plan.
        stale_rows: Synthetic references after a catalogue change.
        error: Expected runtime selector diagnostic.
    """
    plan["assignments"] = [{"template": "welcome", "mission_ids": [101]}]
    existing = {"901": {"experience": 7, "silver": 0}, "902": {"experience": 5, "silver": 3}}
    compiled = tool.compile_plan(report, plan, existing_rewards=existing)
    assert compiled["fixed_rewards"] == {}
    emitted = tmp_path / "rules.json"
    emitted.write_text(json.dumps(compiled["rules"]), encoding="utf-8")
    rules = read_mission_rules(emitted)
    original = {101: {"LimitID": "501", "LogicID0": "701", "BonusID": "901"}}
    assert list(select_mission_rules(original, rules)) == [101]
    with pytest.raises(ValueError, match=error):
        select_mission_rules(stale_rows, rules)


@pytest.mark.parametrize("plan_format", ["json", "toml"])
def test_cli_exports_reviewable_toml(tmp_path, capsys, report, plan, plan_format):
    """Keep the JSON draft and emit optional TOML accepted by the runtime loaders.

    Args:
        tmp_path: Isolated input and output directory.
        capsys: Capture the JSON draft printed to stdout.
        report: Synthetic mission reference report.
        plan: Neutral authored templates and assignments.
        plan_format: Input document format.
    """
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    plan_path = tmp_path / f"plan.{plan_format}"
    if plan_format == "toml":
        plan_path.write_text("# Reviewed teaching plan\n" + tomlkit.dumps(plan), encoding="utf-8")
    else:
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
    existing = tmp_path / "existing.toml"
    existing.write_text('[rewards."901"]\nexperience = 7\nsilver = 0\n', encoding="utf-8")
    output = tmp_path / "review"
    arguments = [
        "--report",
        str(report_path),
        "--plan",
        str(plan_path),
        "--existing-rewards",
        str(existing),
        "--output-dir",
        str(output),
    ]
    tool.main(arguments)
    compiled = json.loads(capsys.readouterr().out)
    assert compiled == tool.compile_plan(report, plan, existing_rewards={"901": {"experience": 7, "silver": 0}})
    rules, rewards = output / "rules.toml", output / "rewards.toml"
    assert set(output.iterdir()) == {rules, rewards}
    assert rules.read_text().startswith("# Authored mission rules.")
    assert "[[rules]]" in rules.read_text()
    assert rewards.read_text().startswith("# Authored fixed rewards.")
    assert '[rewards."902"]' in rewards.read_text()
    assert list(read_mission_rules(rules)) == [(502, 102), (501, 101), (503, 103)]
    assert list(mission_documents(rules, section="rules")) == [(rules, compiled["rules"])]
    assert tool.collect_existing_rewards(mission_documents([existing, rewards], section="rewards")) == {
        "901": {"experience": 7, "silver": 0},
        "902": {"experience": 5, "silver": 3},
    }
    before = {path: path.read_bytes() for path in output.iterdir()}
    with pytest.raises(SystemExit) as error:
        tool.main(arguments)
    assert error.value.code == 2
    assert capsys.readouterr().out == ""
    assert {path: path.read_bytes() for path in output.iterdir()} == before


def test_export_nested_rules_with_empty_fixed_rewards(tmp_path, report, plan):
    """Round-trip nested actions and inline rewards without inventing a bonus ID.

    Args:
        tmp_path: Isolated directory for emitted TOML.
        report: Synthetic mission reference report.
        plan: Neutral authored templates and assignments.
    """
    report["missions"][2]["references"]["bonus_id"] = None
    plan["templates"]["walk"]["rule"] = {
        "action": {
            "copy_scene": {
                "scene_class": 3,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "events": [{"story": 7}, {"cutscene": 8}],
                "victory_exit_seconds": {"json_null": True},
            }
        },
        "client_accept": None,
    }
    plan["assignments"] = [{"template": "walk", "mission_ids": [103]}]
    result = tool.compile_plan(report, plan)
    output = tmp_path / "review"
    tool.export_toml(output, result)
    validated = read_mission_rules(output / "rules.toml")[(503, 103)]
    assert validated.model_dump(mode="json") == tool.Rule.model_validate(result["rules"][0]).model_dump(mode="json")
    assert list(mission_documents(output / "rewards.toml", section="rewards"))[0][1] == {}


def test_export_rolls_back_failed_output(tmp_path, monkeypatch, report, plan):
    """Leave no incomplete export when writing the second document fails.

    Args:
        tmp_path: Isolated output directory.
        monkeypatch: Simulated local write failure.
        report: Synthetic mission reference report.
        plan: Neutral authored templates and assignments.
    """
    result = tool.compile_plan(report, plan)
    output = tmp_path / "review"
    original_open = Path.open

    def fail_second(path, *args, **kwargs):
        if path == output / "rewards.toml":
            raise OSError("simulated full volume")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_second)
    with pytest.raises(OSError, match="simulated full volume"):
        tool.export_toml(output, result)
    assert not output.exists()


@pytest.mark.parametrize("column", ["2026-01-01", "21:04:05", "2026-01-01T21:04:05Z", '"2026-01-01"'])
def test_compiler_direct_toml_requires_explicit_string(tmp_path, capsys, report, plan, column):
    """Keep direct compiler validation strict for date/time literals and quoted strings.

    Args:
        tmp_path: Disposable directory for the input documents and optional output.
        capsys: Capture the CLI output or rejection.
        report: Synthetic mission reference report.
        plan: Independently authored templates and explicit assignments.
        column: Native TOML date/time literal or a deliberately quoted string.
    """
    plan["templates"]["welcome"]["rule"]["branch"] = tomllib.loads(f"column = {column}\nprofession = 1\n")
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report))
    plan_path = tmp_path / "plan.toml"
    plan_path.write_text(tomlkit.dumps(plan))
    output = tmp_path / "review"
    arguments = ["--report", str(report_path), "--plan", str(plan_path), "--output-dir", str(output)]
    if column.startswith('"'):
        tool.main(arguments)
        compiled = json.loads(capsys.readouterr().out)
        assert compiled["rules"][0]["branch"]["column"] == "2026-01-01"
        assert read_mission_rules(output / "rules.toml")[(502, 102)].branch.column == "2026-01-01"
    else:
        with pytest.raises(SystemExit) as failure:
            tool.main(arguments)
        assert failure.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "branch.column" in captured.err
        assert not output.exists()
