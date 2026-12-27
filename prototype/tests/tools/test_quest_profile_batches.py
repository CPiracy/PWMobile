"""Exercise complete catalogue comparisons without retaining all role histories in memory."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import quest_profile_balance as audit
from test_compile_quest_trade_plan import inputs as inputs
from test_mission_trade import cycle as cycle
from test_quest_xp_supply import settings

from pwm.game.global_game import Scene
from pwm.game.global_missions import parse_missions


def comparison(cycle):
    """Provide one removed mission, one new mission and a new recurring rotation.

    Args:
        cycle: Compiled deliveries that are absent from the earlier mount.

    Returns:
        Two separate resolved profiles with the same creation models.
    """
    scene = Scene(6, (0, 0, 0))
    before = settings()
    after = settings()
    before["quest"].append(dict(before["quest"][0], mission_id=7, prerequisite_id=None))
    after["quest"].append(dict(after["quest"][0], mission_id=8, prerequisite_id=None))
    after["mission_trade"] = cycle
    return {
        Path("before"): (scene, before, parse_missions(before["quest"])),
        Path("after"): (scene, after, parse_missions(after["quest"])),
    }


def test_full_catalogue_includes_removed_and_recurring_targets(cycle, capsys):
    """Audit the union of both worlds with or without a filter on direct changes."""
    inputs = comparison(cycle)
    with patch.object(audit, "read_inputs", side_effect=lambda paths: inputs[paths[0]]):
        audit.main(["--profile", "after", "--baseline-profile", "before", "--all-targets", "--model", "1:0"])
    result = json.loads(capsys.readouterr().out)
    rows = result["target_histories"]["models"]["1:0"]
    before = result["comparison"]["baseline_target_histories"]["models"]["1:0"]
    recurring = set(audit.recurring_paths(cycle))
    assert set(rows) == set(before) == set(map(str, set(range(1, 9)) | recurring))
    assert all(rows[str(key)]["reason"] == "recurring_schedule" for key in recurring)
    assert rows["7"]["reason"] == before["8"]["reason"] == "not_configured"
    assert result["comparison"]["route_changes"]["1:0"]["lost_witnesses"] == [7]


def test_profession_files_reuse_mounted_inputs_and_equal_single_model_report(cycle, tmp_path, capsys):
    """Prove per-job files and direct output agree for identical inputs and selected models."""
    inputs = comparison(cycle)
    flags = ["--profile", "after", "--baseline-profile", "before", "--all-targets", "--affected", "--compact"]
    with patch.object(audit, "read_inputs", side_effect=lambda paths: inputs[paths[0]]) as load:
        audit.main([*flags, "--by-profession", str(tmp_path)])
        assert load.call_count == 2
        manifest = json.loads(capsys.readouterr().out)
        assert sorted(manifest["files"]) == ["1", "2"]
        for job, models in (("1", ("1:0", "1:1")), ("2", ("2:0",))):
            file = tmp_path / manifest["files"][job]
            result = json.loads(file.read_text(encoding="utf-8"))
            assert set(result["models"]) == set(models)
            assert result["profile_id"] == manifest["profile_id"]
            assert result["comparison"]["baseline_profile_id"] == manifest["baseline_profile_id"]
            audit.main([*flags, *(item for key in models for item in ("--model", key))])
            assert result == json.loads(capsys.readouterr().out)


def test_batch_rejects_an_unknown_model_before_writing(cycle, tmp_path, capsys):
    """Fail an incomplete request before storing a misleading partial comparison."""
    inputs = comparison(cycle)
    with patch.object(audit, "read_inputs", side_effect=lambda paths: inputs[paths[0]]), pytest.raises(SystemExit):
        audit.main(
            [
                "--profile",
                "after",
                "--all-targets",
                "--model",
                "1:0",
                "--model",
                "7:1",
                "--by-profession",
                str(tmp_path),
            ]
        )
    assert "No mounted creation model" in capsys.readouterr().err
    assert not list(tmp_path.glob("profession-*.json"))


def test_comparison_does_not_mix_with_an_existing_report(cycle, tmp_path):
    """Refuse the entire batch if a later job would collide with an earlier report."""
    inputs = comparison(cycle)
    other = tmp_path / "profession-02.json"
    other.write_text("existing", encoding="utf-8")
    with patch.object(audit, "read_inputs", side_effect=lambda paths: inputs[paths[0]]), pytest.raises(SystemExit):
        audit.main(["--profile", "after", "--all-targets", "--by-profession", str(tmp_path)])
    assert other.read_text(encoding="utf-8") == "existing"
    assert not (tmp_path / "profession-01.json").exists()
