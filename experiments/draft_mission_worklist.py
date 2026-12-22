"""Draft an author worklist from an existing numeric-reference JSON report."""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import tomlkit

from pwm.config.base import read_json_profile

REFERENCE_KEYS = ("limit_id", "logic_id", "bonus_id")
REFERENCE_STATES = ("complete", "incomplete", "missing_row", "invalid")


def reference_catalog_counts(entries, groups, field):
    """Normalize source counts while checking every selected group's members.

    Args:
        entries: Worklist entries with normalized reference values.
        groups: Diagnostic groups listing IDs reused by multiple catalogue rows.
        field: Reference field whose counts are being checked.

    Returns:
        Catalogue row counts keyed by the positive selected reference IDs.

    Raises:
        ValueError: A group is absent, inconsistent or duplicated.
    """
    if not isinstance(groups, list):
        raise ValueError(f"Missing shared reference groups for {field}")
    selected = {}
    for entry in entries:
        if entry[field] is not None:
            selected.setdefault(entry[field], set()).add(entry["mission_id"])
    counts = {}
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError(f"Invalid shared reference group for {field}")
        value, members, count = group.get(field), group.get("selected_mission_ids"), group.get("catalog_matches")
        if (
            type(value) is not int
            or value not in selected
            or value in counts
            or not isinstance(members, list)
            or any(type(member) is not int for member in members)
            or len(members) != len(selected[value])
            or set(members) != selected[value]
            or type(count) is not int
            or count <= 1
            or count < len(members)
        ):
            raise ValueError(f"Inconsistent shared reference group for {field}: {value}")
        counts[value] = count
    if any(len(members) > 1 and value not in counts for value, members in selected.items()):
        raise ValueError(f"Missing shared reference group for {field}")
    return {value: counts.get(value, 1) for value in selected}


def validate_missing_summary(entries, summary):
    """Check optional missing-reference lists against the normalized report rows.

    Args:
        entries: Worklist entries with per-reference availability.
        summary: Reference summary from the diagnostic report.

    Raises:
        ValueError: A missing-reference list is inconsistent with the report rows.
    """

    def check_members(value, expected):
        if (
            not isinstance(value, list)
            or any(type(member) is not int for member in value)
            or len(value) != len(expected)
            or set(value) != expected
        ):
            raise ValueError("Inconsistent missing reference summary")

    missing_rows = {entry["mission_id"] for entry in entries if entry["reference_state"] == "missing_row"}
    if "missing_reference_rows" in summary:
        check_members(summary["missing_reference_rows"], missing_rows)
    if "missing_ids" in summary:
        fields = summary["missing_ids"]
        if not isinstance(fields, dict) or fields.keys() != set(REFERENCE_KEYS):
            raise ValueError("Inconsistent missing reference summary")
        for field in REFERENCE_KEYS:
            expected = {
                entry["mission_id"]
                for entry in entries
                if entry["mission_id"] not in missing_rows and entry[field + "_status"] == "missing"
            }
            check_members(fields[field], expected)


def draft_worklist(report):
    """List reference availability without choosing mission rules or rewards.

    Args:
        report: JSON object produced by the numeric-reference diagnostic.

    Returns:
        Ordered author entries with empty template and parameter selections.

    Raises:
        ValueError: The report is missing reference metadata or has invalid row structure.
    """
    if not isinstance(report, dict) or not isinstance(report.get("reference_summary"), dict):
        raise ValueError("Expected a numeric-reference report with reference_summary")
    rows = report.get("missions")
    if not isinstance(rows, list) or type(report.get("selected")) is not int or report["selected"] != len(rows):
        raise ValueError("Invalid selected mission rows")
    entries, seen = [], set()
    counts = dict.fromkeys(REFERENCE_STATES, 0)
    for row in rows:
        if not isinstance(row, dict) or type(row.get("mission_id")) is not int or row["mission_id"] <= 0:
            raise ValueError("Expected a positive mission ID")
        mission_id = row["mission_id"]
        if mission_id in seen:
            raise ValueError(f"Duplicate mission ID: {mission_id}")
        seen.add(mission_id)
        if "references" not in row:
            raise ValueError(f"Missing references field for mission {mission_id}")
        references = row["references"]
        if references is not None and (not isinstance(references, dict) or references.keys() != set(REFERENCE_KEYS)):
            raise ValueError(f"Invalid reference fields for mission {mission_id}")
        entry = {"mission_id": mission_id}
        for field in ("mis_type", "logic_type"):
            value = row.get(field)
            if value is not None and type(value) is not int:
                raise ValueError(f"Invalid {field} for mission {mission_id}")
            entry[field] = value
        mode = row.get("possible_mode")
        if mode is not None and (not isinstance(mode, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", mode)):
            raise ValueError(f"Invalid possible_mode for mission {mission_id}")
        entry["possible_mode"] = mode
        statuses = []
        for field in REFERENCE_KEYS:
            value = references[field] if references is not None else None
            status = "missing" if value is None else "present" if type(value) is int and value > 0 else "invalid"
            entry[field] = value if status == "present" else None
            entry[field + "_status"] = status
            statuses.append(status)
        if references is None:
            state = "missing_row"
        elif "invalid" in statuses:
            state = "invalid"
        elif "missing" in statuses:
            state = "incomplete"
        else:
            state = "complete"
        counts[state] += 1
        entries.append(entry | {"reference_state": state})
    summary = report["reference_summary"]
    validate_missing_summary(entries, summary)
    limit_counts = reference_catalog_counts(entries, summary.get("ambiguous_limit_ids"), "limit_id")
    bonus_counts = reference_catalog_counts(entries, summary.get("reused_bonus_ids"), "bonus_id")
    shared_counts = {"ambiguous_limit_entries": 0, "shared_bonus_entries": 0, "ambiguous_or_shared_entries": 0}
    for entry in entries:
        limit = limit_counts.get(entry["limit_id"])
        bonus = bonus_counts.get(entry["bonus_id"])
        entry.update(limit_catalog_matches=limit, bonus_catalog_matches=bonus, template=None, parameters=None)
        ambiguous_limit = limit is not None and limit > 1
        shared_bonus = bonus is not None and bonus > 1
        shared_counts["ambiguous_limit_entries"] += ambiguous_limit
        shared_counts["shared_bonus_entries"] += shared_bonus
        shared_counts["ambiguous_or_shared_entries"] += ambiguous_limit or shared_bonus
    return {
        "selected": len(entries),
        "reference_counts": counts,
        "shared_reference_counts": shared_counts,
        "entries": entries,
    }


def group_worklist(worklist):
    """Group diagnostic types while retaining every explicitly reviewable mission ID.

    Args:
        worklist: Normalized numeric-reference worklist in source order.

    Returns:
        Groups with numeric reference counts and empty author selections.
    """
    groups = {}
    for entry in worklist["entries"]:
        key = (entry["mis_type"], entry["logic_type"], entry["possible_mode"])
        group = groups.setdefault(
            key,
            {
                "mis_type": key[0],
                "logic_type": key[1],
                "possible_mode": key[2],
                "mission_ids": [],
                "incomplete_references": 0,
                "ambiguous_limit_entries": 0,
                "shared_bonus_entries": 0,
                "template": None,
                "parameters": None,
            },
        )
        group["mission_ids"].append(entry["mission_id"])
        group["incomplete_references"] += entry["reference_state"] != "complete"
        group["ambiguous_limit_entries"] += (entry["limit_catalog_matches"] or 0) > 1
        group["shared_bonus_entries"] += (entry["bonus_catalog_matches"] or 0) > 1
    return {name: value for name, value in worklist.items() if name != "entries"} | {"groups": list(groups.values())}


def toml_worklist(worklist):
    """Render a reviewable TOML document with explicit empty choices.

    Args:
        worklist: Normalized numeric-reference worklist.

    Returns:
        Commented TOML text retaining all available references and statuses.
    """
    document = tomlkit.document()
    document.add(tomlkit.comment("Author review: choose a template and optional parameters explicitly."))
    document.add(tomlkit.comment("Empty choices do not create mission rules. Missing numeric IDs are omitted."))
    collection = "groups" if "groups" in worklist else "entries"
    if collection == "groups":
        document.add(
            tomlkit.comment("Choose a shared template only when its authored rule applies to every listed ID.")
        )
    for name in ("selected", "reference_counts", "shared_reference_counts"):
        document.add(name, worklist[name])
    rows = tomlkit.aot()
    for entry in worklist[collection]:
        row = tomlkit.table()
        for name, value in entry.items():
            if name == "template":
                row.add(name, "")
            elif name == "parameters":
                row.add(name, tomlkit.inline_table())
            elif value is not None:
                row.add(name, value)
        rows.append(row)
    document.add(collection, rows if rows else [])
    return document.as_string()


def main(argv=None):
    """Write a JSON, CSV or TOML review worklist to standard output.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="Existing numeric-reference JSON report")
    parser.add_argument(
        "--format", choices=("json", "csv", "toml"), default="json", help="Author worklist output format"
    )
    parser.add_argument("--grouped", action="store_true", help="Group diagnostic types for explicit review")
    args = parser.parse_args(argv)
    if args.grouped and args.format == "csv":
        parser.error("Grouped worklists use JSON or TOML")
    try:
        worklist = draft_worklist(read_json_profile(args.report, encoding="utf-8-sig"))
        if args.grouped:
            worklist = group_worklist(worklist)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.format == "json":
        print(json.dumps(worklist, indent=2))
    elif args.format == "toml":
        print(toml_worklist(worklist), end="")
    else:
        fields = (
            "mission_id",
            "mis_type",
            "logic_type",
            "possible_mode",
            *(field for key in REFERENCE_KEYS for field in (key, key + "_status")),
            "reference_state",
            "limit_catalog_matches",
            "bonus_catalog_matches",
            "template",
            "parameters",
        )
        writer = csv.DictWriter(sys.stdout, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(worklist["entries"])


if __name__ == "__main__":
    main()
