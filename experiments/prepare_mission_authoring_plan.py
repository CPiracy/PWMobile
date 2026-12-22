"""Convert reviewed JSON, CSV or TOML worklists to an explicit mission authoring plan."""

import argparse
import csv
import json
from pathlib import Path

import tomlkit
from compile_authored_mission_rules import AuthoringPlan

from pwm.config.base import _unique_fields, read_profile_document


def prepare_plan(entries, templates):
    """Turn explicit worklist choices into author assignments.

    Args:
        entries: Reviewed rows with mission IDs, template names and optional overrides.
        templates: Independently authored named templates.

    Returns:
        An authoring plan suitable for the separate reference compiler.

    Raises:
        ValueError: A row, assignment or template selection is ambiguous or invalid.
    """
    if not isinstance(entries, list) or not isinstance(templates, dict):
        raise ValueError("Expected worklist entries and named templates")
    assignments, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or {"mission_id", "mission_ids"} <= entry.keys():
            raise ValueError("Expected a positive mission ID or explicit group membership")
        mission_ids = entry.get("mission_ids", [entry.get("mission_id")])
        if (
            not isinstance(mission_ids, list)
            or not mission_ids
            or any(type(mission_id) is not int or mission_id <= 0 for mission_id in mission_ids)
        ):
            raise ValueError("Expected a positive mission ID or explicit group membership")
        for mission_id in mission_ids:
            if mission_id in seen:
                raise ValueError(f"Duplicate mission ID {mission_id}")
            seen.add(mission_id)
        mission_id = mission_ids[0]
        if not {"template", "parameters"} <= entry.keys():
            raise ValueError(f"Incomplete review fields for mission {mission_id}")
        name, parameters = entry["template"], entry["parameters"]
        if parameters is not None and (
            not isinstance(parameters, dict) or parameters.keys() - {"rule_overrides", "reward_overrides"}
        ):
            raise ValueError(f"Invalid parameters for mission {mission_id}")
        if name is None or name == "":
            if parameters:
                raise ValueError(f"Parameters without a template for mission {mission_id}")
            continue
        if not isinstance(name, str) or name not in templates:
            raise ValueError(f"Unknown template {name!r} for mission {mission_id}")
        assignments.append({"mission_ids": mission_ids, "template": name, **(parameters or {})})
    if not assignments:
        raise ValueError("No reviewed assignments")
    plan = AuthoringPlan.model_validate({"templates": templates, "assignments": assignments})
    try:
        return json.loads(json.dumps(plan.model_dump(exclude_defaults=True)))
    except TypeError as error:
        raise ValueError(f"Invalid authored plan value: {error}") from error


def read_worklist(path):
    """Read the three review fields from a generated worklist.

    Args:
        path: Local JSON, CSV or TOML review document.

    Returns:
        Rows containing the reviewed mission selections.

    Raises:
        ValueError: The file format, field layout or CSV values are invalid.
    """
    if path.suffix.lower() in {".json", ".toml"}:
        report = read_profile_document(path)
        if not isinstance(report, dict) or type(report.get("selected")) is not int:
            raise ValueError("Invalid reviewed worklist")
        if "groups" in report:
            groups = report["groups"]
            if (
                "entries" in report
                or not isinstance(groups, list)
                or any(
                    not isinstance(group, dict)
                    or "mission_id" in group
                    or not isinstance(group.get("mission_ids"), list)
                    or not group["mission_ids"]
                    for group in groups
                )
                or report["selected"] != sum(len(group["mission_ids"]) for group in groups)
            ):
                raise ValueError("Invalid reviewed grouped worklist")
            return groups
        entries = report.get("entries")
        if (
            not isinstance(entries, list)
            or report["selected"] != len(entries)
            or any(
                not isinstance(entry, dict) or "mission_id" not in entry or "mission_ids" in entry for entry in entries
            )
        ):
            raise ValueError("Invalid reviewed worklist")
        return entries
    if path.suffix.lower() != ".csv":
        raise ValueError("Expected a .json, .csv or .toml worklist")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        names = rows.fieldnames
        if not names or len(names) != len(set(names)) or not {"mission_id", "template", "parameters"} <= set(names):
            raise ValueError("Invalid CSV worklist header")
        entries = []
        for row in rows:
            if None in row or None in row.values():
                raise ValueError("Invalid CSV worklist row")
            value = row["mission_id"].strip()
            if not value.isascii() or not value.isdecimal() or str(int(value)) != value:
                raise ValueError(f"Invalid CSV mission ID {value!r}")
            entries.append(
                {
                    "mission_id": int(value),
                    "template": row["template"],
                    "parameters": json.loads(row["parameters"], object_pairs_hook=_unique_fields)
                    if row["parameters"]
                    else None,
                }
            )
    return entries


def main(argv=None):
    """Read the reviewed worklist and templates and write an explicit authoring plan."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worklist", type=Path, required=True, help="Reviewed JSON, CSV or TOML worklist")
    parser.add_argument(
        "--templates",
        type=Path,
        required=True,
        help="Independent templates JSON object or TOML templates table",
    )
    parser.add_argument("--format", choices=("json", "toml"), default="json", help="Authoring plan output format")
    args = parser.parse_args(argv)
    try:
        entries = read_worklist(args.worklist)
        templates = read_profile_document(args.templates)
        if args.templates.suffix.lower() == ".toml":
            if not isinstance(templates, dict) or set(templates) != {"templates"}:
                raise ValueError("Expected one templates table in the TOML library")
            templates = templates["templates"]
        plan = prepare_plan(entries, templates)
        if args.format == "toml":
            output = "# Explicit author-selected templates and assignments.\n" + tomlkit.dumps(plan)
        else:
            output = json.dumps(plan, indent=2) + "\n"
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    print(output, end="")


if __name__ == "__main__":
    main()
