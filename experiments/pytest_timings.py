#!/usr/bin/env python3
"""Compare pytest JUnit reports without counting subtests as independent cases."""

import argparse
import json
import math
from xml.etree import ElementTree


def seconds(node):
    """Read an elapsed duration from a suite or case.

    Args:
        node: JUnit element with a time attribute.

    Returns:
        Nonnegative elapsed seconds.

    Raises:
        ValueError: A duration is missing, negative or not finite.
    """
    value = float(node.get("time", "nan"))
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid duration for {node.get('name')}")
    return value


def read_run(path):
    """Read a single local pytest run.

    Args:
        path: XML produced with pytest --junitxml.

    Returns:
        Elapsed suite time, individual durations, failures and skips.

    Raises:
        ValueError: The suite is ambiguous or has invalid timing data.
    """
    root = ElementTree.parse(path).getroot()
    (suite,) = root.iter("testsuite")
    cases, failed, skipped = {}, set(), set()
    split_failures = set()
    for case in suite.findall("testcase"):
        name = f"{case.get('classname', '')}::{case.attrib['name']}"
        failure = case.find("failure") is not None
        error = case.find("error") is not None
        if name in cases:
            if name in split_failures and error and not failure:
                cases[name] += seconds(case)
                split_failures.remove(name)
                continue
            raise ValueError(f"Duplicate case: {name}")
        if failure and not error:
            split_failures.add(name)
        cases[name] = seconds(case)
        if failure or error:
            failed.add(name)
        elif case.find("skipped") is not None:
            skipped.add(name)
    if not cases:
        raise ValueError("No test cases in report")
    return seconds(suite), cases, failed, skipped


def summarize(path, baseline=None, top=10):
    """Report slow calls and rank increases among matching successful tests.

    Args:
        path: Current pytest XML report.
        baseline: Optional report from a comparable environment.
        top: Maximum entries per ranking.

    Returns:
        JSON-compatible measurements, with total change only for equal,
        successful selections.

    Raises:
        ValueError: A report is invalid or the ranking size is not positive.
    """
    if top < 1:
        raise ValueError("Use a positive ranking size")
    elapsed, cases, failed, skipped = read_run(path)
    slowest = sorted(cases, key=lambda key: (-cases[key], key))[:top]
    report = {
        "wall_seconds": elapsed,
        "case_seconds": round(math.fsum(cases.values()), 6),
        "cases": len(cases),
        "failed": len(failed),
        "skipped": len(skipped),
        "slowest": [{"case": key, "seconds": cases[key]} for key in slowest],
    }
    if baseline is not None:
        previous, old, errors, skips = read_run(baseline)
        common = (cases.keys() & old.keys()) - failed - skipped - errors - skips
        changes = {
            key: round(cases[key] - old[key], 6)
            for key in common
            if cases[key] > old[key]
        }
        ranked = sorted(changes, key=lambda key: (-changes[key], key))[:top]
        complete = len(common) == len(cases) == len(old)
        report.update(
            compared=len(common),
            added=len(cases.keys() - old.keys()),
            removed=len(old.keys() - cases.keys()),
            wall_delta_seconds=round(elapsed - previous, 6) if complete else None,
            slowdowns=[
                {"case": key, "seconds": cases[key], "delta_seconds": changes[key]}
                for key in ranked
            ],
        )
    return report


def main():
    """Print a local JSON summary without changing either test report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="Current pytest --junitxml report")
    parser.add_argument("--baseline", help="Reference pytest XML report")
    parser.add_argument(
        "--top", type=int, default=10, help="Maximum entries per ranking"
    )
    args = parser.parse_args()
    try:
        result = summarize(args.report, args.baseline, args.top)
    except (OSError, ValueError, KeyError, ElementTree.ParseError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
