"""List unconfigured server missions and their direct catalog predecessors.

Run from the checkout with the prototype environment, for example:
    prototype/.venv/bin/python experiments/inspect_missing_missions.py \
        --profile maps.toml --profile missions.toml --supported-types-only

Use all profile documents in their normal launch order. Add
--configured-parent-only or --predecessor 11 for direct-link filtering,
and repeat --mode (for example manual or automatic_delivery) to select
possible trigger modes. Add --references to list the numeric keys for
authoring rule and reward profiles with their reference summary. This diagnostic
does not establish admission, objectives or rewards for omitted missions.
"""

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from pwm.config.acceptance import continuation_modes
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_links,
)
from pwm.config.mission_rules import SERVER_ACTION_TYPES, client_route_parent
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_missions import parse_missions


def client_routes(catalog, configured, missing):
    """Find single client-only paths from configured missions to missing rows.

    Args:
        catalog: Validated mission graph.
        configured: IDs already handled by the selected profile.
        missing: Unconfigured server destinations.

    Returns:
        Routes passing the loader's structural checks, without verifying triggers.
    """
    routes = {}
    configured = set(configured)
    for parent in configured.intersection(catalog):
        child = catalog[parent][1].get("NextMisID0")
        steps = []
        seen = set()
        while child in catalog and child not in missing and child not in configured and child not in seen:
            seen.add(child)
            steps.append(child)
            child = catalog[child][1].get("NextMisID0")
        if not steps or child not in missing:
            continue
        try:
            source = client_route_parent(catalog, configured, child, steps)
        except ValueError:
            continue
        routes[child] = {"parent": source, "client_steps": steps}
    return routes


def summarize_references(rows, references, columns):
    """Report absent references and selected IDs shared by multiple catalog rows.

    Args:
        rows: Selected report rows with normalized reference values.
        references: Numeric reference rows from the entire catalog.
        columns: Report field names mapped to their catalog columns.

    Returns:
        Ambiguous limit IDs, reusable bonus references and missing selected keys.
    """
    selected = {row["mission_id"]: row["references"] for row in rows if row["references"] is not None}
    summary = {}
    for field, name in (("limit_id", "ambiguous_limit_ids"), ("bonus_id", "reused_bonus_ids")):
        counts = Counter(int(row[columns[field]]) for row in references.values())
        groups = {}
        for mission_id, values in selected.items():
            value = values[field]
            if value is not None and counts[value] > 1:
                groups.setdefault(value, []).append(mission_id)
        summary[name] = [
            {field: value, "selected_mission_ids": ids, "catalog_matches": counts[value]}
            for value, ids in sorted(groups.items())
        ]
    summary["missing_reference_rows"] = [row["mission_id"] for row in rows if row["references"] is None]
    summary["missing_ids"] = {
        field: [key for key, values in selected.items() if values[field] is None] for field in columns
    }
    return summary


def missing_missions(
    root,
    catalog,
    configured,
    *,
    supported_types_only=False,
    configured_parent_only=False,
    client_routes_only=False,
    predecessor=None,
    modes=(),
    include_references=False,
):
    """List every matching missing server mission and its unverified admission links.

    Args:
        root: Localized numeric catalog root for the existing trigger classifier.
        catalog: Validated links and type pairs from the server's catalog reader.
        configured: Mission IDs present in the resolved server profile.
        supported_types_only: Include only type pairs understood by the rule loader.
        configured_parent_only: Require at least one configured direct predecessor.
        client_routes_only: Require a configured source through client-only steps.
        predecessor: Optional direct predecessor ID to select.
        modes: Optional possible trigger modes to include.
        include_references: Include positive rule and reward reference IDs and their summary.
            Missing fields are null; no rule or reward values are inferred.

    Returns:
        Total missing server missions, selected rows, and their admission status.
    """
    missing = {
        key
        for key, (client, _, _) in catalog.items()
        if not client and key not in configured
    }
    supported_types = {pair for pairs in SERVER_ACTION_TYPES.values() for pair in pairs}
    candidates = {key for key in missing if catalog[key][2] in supported_types}
    possibilities = continuation_modes(root, catalog, candidates)
    incoming = predecessor_links(catalog, missing)
    routes = client_routes(catalog, configured, missing) if client_routes_only else {}
    rows = []
    for key in sorted(missing):
        pair = catalog[key][2]
        supported = key in candidates
        if supported:
            mode = possibilities[key]
        else:
            mode = "unknown_type" if None in pair else "unsupported_type"
        parents = incoming[key]
        if (
            (supported_types_only and not supported)
            or (client_routes_only and key not in routes)
            or (
                configured_parent_only
                and not any(parent in configured for parent in parents)
            )
            or (predecessor is not None and predecessor not in parents)
            or (modes and mode not in modes)
        ):
            continue
        rows.append(
            {
                "mission_id": key,
                "mis_type": pair[0],
                "logic_type": pair[1],
                "possible_mode": mode,
                **({"client_route": routes[key]} if client_routes_only else {}),
                "predecessors": [
                    {
                        "mission_id": parent,
                        "columns": sorted(columns),
                        "configured": parent in configured,
                        "client_only": catalog[parent][0],
                    }
                    for parent, columns in sorted(parents.items())
                ],
            }
        )
    report = {
        "server_missing": len(missing),
        "selected": len(rows),
        "admission": "unverified",
        "missions": rows,
    }
    if include_references:
        columns = {"limit_id": "LimitID", "logic_id": "LogicID0", "bonus_id": "BonusID"}
        references = (
            localized_rows(root, "MisBase", None, tuple(columns.values()), optional=True, canonical_integers=True)
            if rows
            else {}
        )
        for row in rows:
            values = references.get(row["mission_id"])
            if values is None:
                row["references"] = None
                continue
            ids = {key: int(values[column]) for key, column in columns.items()}
            row["references"] = {
                key: value if value > 0 else None for key, value in ids.items()
            }
        report["reference_summary"] = summarize_references(rows, references, columns)
    return report


def main(argv=None):
    """Load a selected profile and print a complete filtered JSON report.

    Profile loading diagnostics go to stderr so stdout remains one JSON document.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile",
        type=Path,
        action="append",
        required=True,
        help="Profile TOML in launch order",
    )
    parser.add_argument(
        "--catalog-root",
        type=Path,
        help="Use this catalog instead of the profile's catalog root",
    )
    parser.add_argument(
        "--supported-types-only",
        action="store_true",
        help="Include known action type pairs",
    )
    parents = parser.add_mutually_exclusive_group()
    parents.add_argument(
        "--client-routes-only",
        action="store_true",
        help="List unambiguous client steps from a configured server mission",
    )
    parents.add_argument(
        "--configured-parent-only",
        action="store_true",
        help="Require a configured direct predecessor",
    )
    parser.add_argument(
        "--predecessor", type=int, help="Include only direct successors of this mission"
    )
    parser.add_argument(
        "--mode",
        action="append",
        help="Include a possible trigger mode; repeat for alternatives",
    )
    parser.add_argument(
        "--references",
        action="store_true",
        help="Include numeric rule and reward reference IDs and their summary",
    )
    args = parser.parse_args(argv)
    if args.predecessor is not None and args.predecessor <= 0:
        parser.error("--predecessor must be positive")
    try:
        with redirect_stdout(sys.stderr):
            files = ConfigFiles.load(args.profile)
            _, options = parse_options(
                [],
                database=":memory:",
                api_port=0,
                game_port=0,
                allow_registration=False,
                require_game=True,
                scenario=resolve_scenario(files),
            )
            root = args.catalog_root or options.game_profession_cdn_root
            if root is None:
                raise ValueError(
                    "Select a catalog with --catalog-root or the profile inputs"
                )
            _, settings = game_options(options)
            configured = parse_missions(settings.get("quest"))
        report = missing_missions(
            root,
            read_mission_links(root),
            configured,
            supported_types_only=args.supported_types_only,
            configured_parent_only=args.configured_parent_only,
            client_routes_only=args.client_routes_only,
            predecessor=args.predecessor,
            modes=args.mode,
            include_references=args.references,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
