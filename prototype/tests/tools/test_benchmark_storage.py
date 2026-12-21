"""Run a tiny paired benchmark as a client of the standalone tool."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "benchmark_storage.py"


def test_identical_snapshots_and_reopening(tmp_path, monkeypatch):
    """Verify a complete small run on both pools.

    Redirect temporary files to the test directory so a leaked database
    or an unclosed Windows handle is observable after the child exits.

    Args:
        tmp_path: Empty directory for the subprocess and its temporary files.
        monkeypatch: Fixture that scopes the temporary directory setting.
    """
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-B", str(TOOL), "--samples", "3", "--warmup", "1"],
        check=True,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    report = json.loads(result.stdout)
    assert report["samples"] == 3 and report["warmup"] == 1
    pools = report["pools"]
    assert set(pools) == {"NullPool", "QueuePool"}
    for scenarios in pools.values():
        assert scenarios["read"]["sql"] == 1
        assert scenarios["purchase"]["sql"] > 1
        assert scenarios["rollback"]["sql"] == scenarios["purchase"]["sql"]
        for operation in ("read", "purchase", "rollback"):
            stats = scenarios[operation]
            assert stats["ops_per_second"] > 0
            assert 0 < stats["median_ms"] <= stats["p95_ms"]
            assert 0 <= stats["cpu_median_ms"] <= stats["cpu_p95_ms"]
        assert scenarios["after_rollback"] == 0
        assert scenarios["reopened_sales"] == 5
        assert scenarios["winner"] in (2, 3)
    assert pools["NullPool"]["purchase"]["sql"] == pools["QueuePool"]["purchase"]["sql"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("flag, value", [("--samples", "0"), ("--samples", "301"), ("--warmup", "-1")])
def test_refuse_unbounded_runs(flag, value):
    """Check that the CLI rejects invalid trial counts.

    Args:
        flag: Sampling or warmup option.
        value: Out-of-range command-line value.
    """
    result = subprocess.run([sys.executable, "-B", str(TOOL), flag, value], capture_output=True, text=True)
    assert result.returncode == 2 and flag in result.stderr


def test_projection_readers_measure_the_same_rows(tmp_path, monkeypatch):
    """Compare four read paths on a disposable snapshot with optional stats.

    Args:
        tmp_path: Empty directory for SQLite and its journal.
        monkeypatch: Test-local temporary directory selection.
    """
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-B", str(TOOL), "--compare-reads", "--samples", "4", "--warmup", "1"],
        check=True,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    report = json.loads(result.stdout)
    assert "pools" not in report
    reads = report["reads"]
    assert reads["rows"] == 2 and reads["fields"] == 27
    assert set(reads["methods"]) == {"sqlite3", "core", "session", "orm"}
    for stats in reads["methods"].values():
        assert stats["sql"] == 1
        assert 0 < stats["median_ms"] <= stats["p95_ms"]
        assert 0 <= stats["cpu_median_ms"] <= stats["cpu_p95_ms"]
    assert not list(tmp_path.iterdir())
