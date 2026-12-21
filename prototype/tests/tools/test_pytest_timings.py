"""Verify timing comparisons for pytest JUnit reports."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from pytest_timings import summarize


@pytest.fixture
def runs(tmp_path):
    """Provide two runs with subtests, a changed selection, and a failure.

    Args:
        tmp_path: Isolated test directory.

    Returns:
        Paths to the reference and current suite.
    """
    base = tmp_path / "before.xml"
    base.write_text(
        '<testsuites><testsuite tests="99" time="3.5">'
        '<testcase classname="a" name="check" time="2"/>'
        '<testcase classname="b" name="check" time="3"/>'
        '<testcase classname="c" name="old" time="1"/>'
        "</testsuite></testsuites>"
    )
    current = tmp_path / "after.xml"
    current.write_text(
        '<testsuites><testsuite tests="120" time="4.25">'
        '<testcase classname="a" name="check" time="4"/>'
        '<testcase classname="b" name="check" time="0"><skipped/></testcase>'
        '<testcase classname="d" name="new" time="3"><failure/><failure/></testcase>'
        "</testsuite></testsuites>"
    )
    return base, current


def test_parallel_wall_time_and_comparable_cases(runs):
    """Count cases once and exclude unsuccessful cases from the comparison.

    Args:
        runs: Reference and current reports.
    """
    base, current = runs
    result = summarize(current, base)
    assert result["wall_seconds"] == 4.25
    assert result["case_seconds"] == 7
    assert result["cases"] == 3
    assert result["failed"] == result["skipped"] == 1
    assert result["added"] == result["removed"] == result["compared"] == 1
    assert result["wall_delta_seconds"] is None
    assert result["slowdowns"] == [{"case": "a::check", "seconds": 4, "delta_seconds": 2}]


def test_report_without_baseline_is_not_a_comparison(runs):
    """Verify that the command works with only a current report.

    Args:
        runs: Two small reports.
    """
    script = Path(__file__).resolve().parents[3] / "experiments/pytest_timings.py"
    result = subprocess.run([sys.executable, script, runs[0], "--top", "1"], capture_output=True, check=True)
    report = json.loads(result.stdout)
    assert report["slowest"] == [{"case": "b::check", "seconds": 3}]
    assert "slowdowns" not in report


def test_same_selection_can_compare_elapsed_time(runs):
    """Compare total elapsed seconds only with a matching successful suite.

    Args:
        runs: Two small reports.
    """
    base, current = runs
    current.write_text(base.read_text().replace('time="3.5"', 'time="2.25"'))
    result = summarize(current, base)
    assert result["wall_delta_seconds"] == -1.25
    assert result["compared"] == 3
    assert not result["slowdowns"]


@pytest.mark.parametrize("duration", ["nan", "inf", "-1", "unknown"])
def test_invalid_duration_is_not_reported_as_a_success(tmp_path, duration):
    """Reject malformed timing data.

    Args:
        tmp_path: Isolated test directory.
        duration: Invalid elapsed seconds.
    """
    report = tmp_path / "run.xml"
    report.write_text(f'<testsuite time="1"><testcase name="a" time="{duration}"/></testsuite>')
    with pytest.raises(ValueError):
        summarize(report)


def test_empty_suite_cannot_claim_a_speedup(tmp_path):
    """Reject timing comparisons when pytest did not collect any cases.

    Args:
        tmp_path: Isolated test directory.
    """
    report = tmp_path / "empty.xml"
    report.write_text('<testsuite time="0"/>')
    with pytest.raises(ValueError, match="No test cases"):
        summarize(report, report)


@pytest.mark.parametrize("second", ["error", "failure", "skipped", "success"])
def test_split_teardown_error_is_part_of_the_failed_case(tmp_path, second):
    """Combine the two pytest phases without accepting duplicate test runs.

    Args:
        tmp_path: Isolated test directory.
        second: Outcome in the second row for the same case.
    """
    report = tmp_path / "phases.xml"
    outcome = "" if second == "success" else f"<{second}/>"
    report.write_text(
        '<testsuite time="1"><testcase name="both" time="0.5"><failure/></testcase>'
        f'<testcase name="both" time="0.25">{outcome}</testcase></testsuite>'
    )
    if second != "error":
        with pytest.raises(ValueError, match="Duplicate case"):
            summarize(report)
        return
    result = summarize(report, report)
    assert result["cases"] == result["failed"] == 1
    assert result["case_seconds"] == 0.75
    assert result["compared"] == 0
    assert result["wall_delta_seconds"] is None
