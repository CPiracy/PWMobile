"""Audit gameplay progress locally or against GitHub issue JSON on stdin."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys


PROGRESS = Path(__file__).resolve().parents[1] / "research" / "gameplay-progress.md"
PRIORITY = "🔴🟠🟡🔵⚪🟢"


def check_progress(text, issues=None, *, release=None):
    """Return ordered markers per issue and reject inconsistent progress.

    Args:
        text: Markdown table with one row per tracked issue.
        issues: Optional GitHub issue list including number, title, state, body and optional milestone.
        release: Return only this release after validating the whole table.

    Returns:
        Mapping from issue numbers to criterion colors in checkbox order.

    Raises:
        ValueError: A row, priority, title or acceptance state disagrees.
    """
    remote = None if issues is None else {item["number"]: item for item in issues}
    rows = {}
    releases = {}
    current = None
    for line in text.splitlines():
        if heading := re.fullmatch(r"### (v[0-9]+[.][0-9]+)", line):
            current = heading[1]
        if not line.startswith("|") or "[#" not in line:
            continue
        _, status, link, _, colors, _, _ = (cell.strip() for cell in line.split("|"))
        match = re.fullmatch(r"\[#(\d+)\]\(https://github\.com/CPiracy/PWMobile/issues/\1\)", link)
        if not match:
            raise ValueError(f"Invalid issue link: {link}")
        number = int(match[1])
        marks = colors.replace(" ", "")
        if number in rows or not marks or set(marks) - set(PRIORITY):
            raise ValueError(f"#{number}: duplicate row or invalid criteria")
        if status != min(marks, key=PRIORITY.index):
            raise ValueError(f"#{number}: incorrect priority")
        rows[number] = marks
        releases[number] = current
        if remote is None:
            continue
        if number not in remote:
            raise ValueError(f"#{number}: missing issue")
        issue = remote[number]
        if current and "milestone" in issue:
            title = (issue["milestone"] or {}).get("title", "")
            if title.split()[:1] != [current]:
                raise ValueError(f"#{number}: expected milestone {current}")
        checked = re.findall(r"^- \[([ xX])\] ", issue["body"], re.MULTILINE)
        if [mark != " " for mark in checked] != [color == "🟢" for color in marks]:
            raise ValueError(f"#{number}: acceptance criteria changed")
        if (issue["state"].lower() == "closed") != (status == "🟢"):
            raise ValueError(f"#{number}: check issue state")
        if not re.match(rf"^{status} [^{PRIORITY}\s]", issue["title"]):
            raise ValueError(f"#{number}: expected title prefix {status}")
    if not rows:
        raise ValueError("No gameplay issues found")
    if remote is not None:
        for number in remote.keys() - rows.keys():
            if remote[number]["title"].startswith(tuple(PRIORITY)):
                raise ValueError(f"#{number}: missing progress row")
    if release is not None:
        if release not in releases.values():
            raise ValueError(f"No gameplay issues for {release}")
        return {number: marks for number, marks in rows.items() if releases[number] == release}
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github", action="store_true", help="Read GitHub issue JSON from stdin")
    parser.add_argument("--release", help="Report one release, for example v0.1")
    args = parser.parse_args()
    rows = check_progress(PROGRESS.read_text(encoding="utf-8"),
                          json.load(sys.stdin) if args.github else None, release=args.release)
    for name, values in (("Issues", [min(row, key=PRIORITY.index) for row in rows.values()]),
                         ("Criteria", "".join(rows.values()))):
        counts = Counter(values)
        print(name, len(values), *(f"{color} {counts[color]}" for color in PRIORITY))
