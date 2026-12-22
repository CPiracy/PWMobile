"""Convert reviewed JSON or CSV worklists to an explicit mission authoring plan."""

import argparse
import csv
import json
from pathlib import Path

from compile_authored_mission_rules import AuthoringPlan

from pwm.config.base import _unique_fields, read_json_profile


def prepare_plan(entries, templates):
    """Turn explicit worklist choices into individual assignments.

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
        if not isinstance(entry, dict) or type(entry.get("mission_id")) is not int or entry["mission_id"] <= 0:
            raise ValueError("Expected a positive mission ID")
        mission_id = entry["mission_id"]
        if mission_id in seen:
            raise ValueError(f"Duplicate mission ID {mission_id}")
        seen.add(mission_id)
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
        assignments.append({"mission_ids": [mission_id], "template": name, **(parameters or {})})
    if not assignments:
        raise ValueError("No reviewed assignments")
    plan = AuthoringPlan.model_validate({"templates": templates, "assignments": assignments})
    return plan.model_dump(mode="json", exclude_defaults=True)


def read_worklist(path):
    """Read the three review fields from a generated worklist.

    Args:
        path: Local JSON or CSV review document.

    Returns:
        Rows containing the reviewed mission selections.

    Raises:
        ValueError: The file format, field layout or CSV values are invalid.
    """
    if path.suffix.lower() == ".json":
        report = read_json_profile(path, encoding="utf-8-sig")
        if (
            not isinstance(report, dict)
            or not isinstance(report.get("entries"), list)
            or type(report.get("selected")) is not int
            or report["selected"] != len(report["entries"])
        ):
            raise ValueError("Invalid reviewed JSON worklist")
        return report["entries"]
    if path.suffix.lower() != ".csv":
        raise ValueError("Expected a .json or .csv worklist")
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
    """Read the reviewed worklist and the authored templates and write one JSON plan."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worklist", type=Path, required=True, help="Reviewed JSON or CSV worklist")
    parser.add_argument(
        "--templates",
        type=Path,
        required=True,
        help="JSON object with independently authored templates",
    )
    args = parser.parse_args(argv)
    try:
        entries = read_worklist(args.worklist)
        templates = read_json_profile(args.templates, encoding="utf-8-sig")
        plan = prepare_plan(entries, templates)
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    main()
