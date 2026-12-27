"""Read a cross-profession comparison one verified profession file at a time."""

import json

import pytest
from quest_profile_balance import compare_histories
from quest_profile_summary import main, summarize_matrix


@pytest.fixture
def matrix(tmp_path):
    """Emit the same three target IDs for two professions with a common XP gate.

    Args:
        tmp_path: Directory for independent JSON reports.

    Returns:
        The file manifest generated for a comparison.
    """
    manifest = {"profile_id": "after", "baseline_profile_id": "before", "files": {}}
    for job, models in ((0, ("0:0", "0:1")), (1, ("1:0",))):
        prior = {"models": {model: {key: {"turn_ins": [int(key)]} for key in ("20", "21", "22")} for model in models}}
        blocked = {"turn_ins": [12, 21], "first_unfunded_level": {"mission_id": 12, "required_xp": 100}}
        after = {
            "models": {
                model: {
                    "20": {"turn_ins": [20]} if job == 0 else {"reason": "profession"},
                    "21": blocked,
                    "22": {"reason": "search_limit"},
                }
                for model in models
            }
        }
        part = {
            "profile_id": "after",
            "target_histories": after,
            "comparison": {
                "baseline_profile_id": "before",
                "baseline_target_histories": prior,
                "route_changes": compare_histories(prior, after),
                "changed_rules": {"12": ["access"]},
                "dependent_missions": [21],
            },
        }
        name = f"profession-{job:02}.json"
        (tmp_path / name).write_text(json.dumps(part), encoding="utf-8")
        manifest["files"][str(job)] = name
    return manifest


def test_cli_counts_distinct_goals_separately_from_model_pairs(matrix, tmp_path, capsys):
    """Preserve losses and incomplete searches without triple-counting a family."""
    report = tmp_path / "manifest.json"
    report.write_text(json.dumps(matrix), encoding="utf-8")
    main(["--report", str(report), "--by-profession", str(tmp_path)])
    result = json.loads(capsys.readouterr().out)
    current = result["current"]
    assert current["profile_id"] == "after" and len(current["by_profession"]) == 2
    assert len(current["by_model"]) == 3
    assert current["totals"]["pairs"] == 9
    assert current["totals"]["targets"] == 3
    assert current["totals"]["ordered_targets"] == 2
    assert current["totals"]["without_order"] == [22]
    assert current["totals"]["admitted_targets"] == 1
    assert current["totals"]["statuses"] == {
        "admission_witness": 2,
        "search_limit": 3,
        "profession": 1,
        "example_needs_experience": 3,
    }
    assert result["baseline"]["totals"]["admitted_targets"] == 3
    change = result["comparison"]
    assert change["direct_changes"] == 1 and change["dependent_missions"] == 1
    assert change["deferred_causes"] == {"example_needs_experience": {"12": {"pairs": 3, "targets": [21]}}}
    assert change["lost_witnesses"] == {"1:0": [20]}
    assert change["unresolved_witnesses"] == {key: [22] for key in ("0:0", "0:1", "1:0")}


@pytest.mark.parametrize("mistake", ["profile", "baseline", "cohort", "scope", "changes", "filename"])
def test_do_not_combine_incompatible_profession_reports(matrix, tmp_path, mistake):
    """Reject mixed profile generations, swapped models and partial target scopes."""
    path = tmp_path / matrix["files"]["1"]
    part = json.loads(path.read_text(encoding="utf-8"))
    match mistake:
        case "profile":
            part["profile_id"] = "elsewhere"
        case "baseline":
            part["comparison"]["baseline_profile_id"] = "later"
        case "cohort":
            models = part["target_histories"]["models"]
            models["0:0"] = models.pop("1:0")
        case "scope":
            del part["target_histories"]["models"]["1:0"]["22"]
        case "changes":
            part["comparison"]["changed_rules"] = {"13": ["access"]}
        case "filename":
            matrix["files"]["1"] = "../wrong.json"
    path.write_text(json.dumps(part), encoding="utf-8")
    with pytest.raises(ValueError, match="profession"):
        summarize_matrix(matrix, tmp_path)


def test_one_sided_matrix_has_no_artificial_baseline(matrix, tmp_path):
    """Handle a target-only run with no older server profile."""
    del matrix["baseline_profile_id"]
    for name in matrix["files"].values():
        path = tmp_path / name
        part = json.loads(path.read_text(encoding="utf-8"))
        del part["comparison"]
        path.write_text(json.dumps(part), encoding="utf-8")
    summary = summarize_matrix(matrix, tmp_path)
    assert set(summary) == {"current"}
    assert summary["current"]["totals"]["pairs"] == 9
