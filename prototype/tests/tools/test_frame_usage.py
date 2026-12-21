"""Exercise usage reporting against synthetic capture manifests and request logs."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "experiments/frame_usage.py"


@pytest.fixture
def manifest(tmp_path):
    """Provide three capture paths with one exact pixel duplicate.

    Args:
        tmp_path: Private directory for the usage records.

    Returns:
        Path to the synthetic deduplication manifest.
    """
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"frames": {"a.png": "a.png", "b.png": "a.png", "scene/c.png": "scene/c.png"}}))
    return path


def run_report(manifest, journal_text=None):
    """Invoke the CLI with the supplied literal JSON Lines records.

    Args:
        manifest: Capture manifest path.
        journal_text: Content of the request journal, or None for absent data.

    Returns:
        Result of running the command, after checking that inputs were preserved.
    """
    args = [sys.executable, SCRIPT, manifest]
    files = [manifest]
    if journal_text is not None:
        journal = manifest.parent / "requests.jsonl"
        journal.write_text(journal_text, encoding="utf-8")
        files.append(journal)
        args.extend(["--journal", journal])
    before = {path: path.read_bytes() for path in files}
    result = subprocess.run(args, capture_output=True, text=True)
    assert {path: path.read_bytes() for path in files} == before
    return result


def test_counts_actual_requests_and_repeat_frames_with_exact_cost(manifest):
    """Count actual frame references independently of pixel duplicates.

    Args:
        manifest: Synthetic capture manifest.
    """
    result = run_report(
        manifest,
        '{"request_id":"r1","frames":["a.png","b.png"],"input_tokens":15,"output_tokens":2,"cost_usd":0.1}\n'
        '{"request_id":"r2","frames":["b.png","scene/c.png","b.png"],"input_tokens":20,'
        '"output_tokens":3,"cost_usd":0.2}\n',
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["request_count"] == 2
    assert report["frame_occurrences"] == 5
    assert report["distinct_frames"] == 3
    assert report["repeated_frame_occurrences"] == 2
    assert report["distinct_pixel_frames"] == 2
    assert report["repeated_pixel_frame_occurrences"] == 3
    assert report["usage"] == {
        "input_tokens": {"total": 35, "covered_requests": 2},
        "output_tokens": {"total": 5, "covered_requests": 2},
        "cost_usd": {"total": "0.3", "covered_requests": 2},
    }


def test_incomplete_measurements_are_unknown(manifest):
    """Report null totals for fields missing in any request, including explicit null.

    Args:
        manifest: Synthetic capture manifest.
    """
    result = run_report(
        manifest,
        '{"request_id":"1","frames":["a.png"],"input_tokens":0,"output_tokens":1,"cost_usd":0}\n'
        '{"request_id":"2","frames":["b.png"],"input_tokens":null,"output_tokens":4}\n',
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["usage"] == {
        "input_tokens": {"total": None, "covered_requests": 1},
        "output_tokens": {"total": 5, "covered_requests": 2},
        "cost_usd": {"total": None, "covered_requests": 1},
    }


def test_missing_journal_reports_no_measured_totals(manifest):
    """Keep counters and costs unknown when no journal is provided.

    Args:
        manifest: Synthetic capture manifest.
    """
    result = run_report(manifest)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    for key in (
        "request_count",
        "frame_occurrences",
        "distinct_frames",
        "repeated_frame_occurrences",
        "distinct_pixel_frames",
        "repeated_pixel_frame_occurrences",
    ):
        assert report[key] is None
    assert report["usage"] == {
        "input_tokens": {"total": None, "covered_requests": None},
        "output_tokens": {"total": None, "covered_requests": None},
        "cost_usd": {"total": None, "covered_requests": None},
    }


def test_present_empty_journal_reports_no_requests(manifest):
    """Record zero for a measured empty series.

    Args:
        manifest: Synthetic capture manifest.
    """
    result = run_report(manifest, "")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["request_count"] == 0
    assert report["frame_occurrences"] == 0
    assert report["usage"]["input_tokens"] == {"total": 0, "covered_requests": 0}
    assert report["usage"]["cost_usd"] == {"total": "0", "covered_requests": 0}


@pytest.mark.parametrize(
    "journal,diagnostic",
    [
        ('{"request_id":"r","frames":["unknown.png"]}\n', "unknown.png"),
        ('{"request_id":"r","frames":["review/a.png"]}\n', "review/a.png"),
        ('{"request_id":"r","frames":["../a.png"]}\n', "../a.png"),
        ('{"request_id":"r","frames":["a.png"]}\n{"request_id":"r","frames":["b.png"]}\n', "request_id"),
        ('{"request_id":"r","frames":["a.png"],"input_tokens":-1}\n', "input_tokens"),
        ('{"request_id":"r","frames":["a.png"],"output_tokens":true}\n', "output_tokens"),
        ('{"request_id":"r","frames":["a.png"],"cost_usd":NaN}\n', "cost_usd"),
        ('{"request_id":"r","frames":["a.png"],"cost_usd":-0.1}\n', "cost_usd"),
        ('{"request_id":"r","frames":"a.png"}\n', "frames"),
        ('{"frames":["a.png"]}\n', "request_id"),
    ],
)
def test_invalid_records_are_rejected_without_a_partial_report(manifest, journal, diagnostic):
    """Reject non-actual, invalid or ambiguous usage records.

    Args:
        manifest: Synthetic capture manifest.
        journal: Invalid request log content.
        diagnostic: Expected diagnostic fragment identifying the rejected input.
    """
    result = run_report(manifest, journal)
    assert result.returncode != 0
    assert not result.stdout
    assert diagnostic in result.stderr


def test_cost_precision_is_preserved_beyond_the_default_decimal_context(manifest):
    """Sum measured decimal costs without rounding them to the default precision.

    Args:
        manifest: Synthetic capture manifest.
    """
    result = run_report(
        manifest,
        '{"request_id":"r1","frames":["a.png"],"cost_usd":0.123456789012345678901234567890}\n'
        '{"request_id":"r2","frames":["b.png"],"cost_usd":0.000000000000000000000000000001}\n',
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["usage"]["cost_usd"]["total"] == "0.123456789012345678901234567891"
