"""Report per-command server routing and local fixture evidence without client files."""

import argparse
import inspect
import json
import textwrap
from collections import Counter, defaultdict
from pathlib import Path

from command_coverage import dispatch_sites, literal_response_checks, literal_sends
from guild_authority_fixture import MEMBER_LIST, UPDATE_AUTHORITY
from protocol.examples import PACKETS, PROFILES, example_body
from protocol.inbound_cases import validate_requests
from protocol.observe_global import Layouts
from protocol.outbound import outgoing_sites
from protocol.outbound_cases import OUTBOUND_CASES
from protocol.route_effects import REFUSALS, REPLIES, SCENARIO_REPLIES, SCENE_MARKERS, STATE

from pwm.game import global_game
from pwm.protocol.catalog import COMMANDS


def inventory(*, indirect=None):
    """Separate dispatch branches, offline checks and corpus cases for each direction."""
    source = textwrap.dedent(inspect.getsource(global_game.GameHandler.dispatch))
    routes = (set(dispatch_sites(source, vars(global_game))) - {1}) | {global_game.LOGIN}
    tests = sorted((Path(__file__).resolve().parents[2] / "prototype/tests").rglob("test_*.py"))
    sends = literal_sends(tests)
    checks = literal_response_checks(tests)
    layouts = Layouts()
    absent = routes.difference(COMMANDS)
    if absent:
        raise ValueError(f"Unmapped dispatch numbers: {sorted(absent)}")
    profiles = {int(key): source for source, examples in PROFILES.items() for key in examples}
    scenarios = {number: profiles[anchor] for number, (anchor, _) in (SCENARIO_REPLIES | SCENE_MARKERS).items()}
    scenarios.update({number: case for case, checks_by_number in OUTBOUND_CASES.items() for number in checks_by_number})
    send_sites, unresolved = outgoing_sites()
    if indirect is not None:
        indirect.update(unresolved)
    rows = {}
    for number, descriptor in COMMANDS.items():
        direction = descriptor.name[:2]
        packet = PACKETS.get(str(number), {})
        cases = Counter(
            layouts.classify(direction, number, example_body(number, name)) for name in packet.get("cases", {})
        )
        rows[number] = dict(
            direction=direction,
            fields=len(descriptor.fields),
            route=number in routes,
            profile_source=profiles.get(number),
            expected_reply=REPLIES[number][0] if number in REPLIES else None,
            expected_refusal=REFUSALS[number][0] if number in REFUSALS else None,
            expected_state=STATE.get(number),
            scenario_source=scenarios.get(number),
            outbound_sites=send_sites.get(number, []),
            literal_test_sites=len(sends.get(number, ()))
            if direction == "CG"
            else sum(map(len, checks.get(number, {}).values())),
            cases=dict(cases),
        )
    return rows


def validate_observations(rows, report, *, guild_fixture=False):
    """Compare outbound wire evidence with the static inventory.

    Args:
        rows: Server dispatch and send sites by command number.
        report: Completed local TCP observation without payloads.
        guild_fixture: Require and report the two extra replies from the guild exercise separately.

    Returns:
        Counts by wire outcome, with a separate breakdown for fixture-only replies if requested.

    Raises:
        ValueError: A reply is missing, unverified or outside the selected inventory.
    """
    if report["exit_status"] or report["excluded"] or not report["passed"]:
        raise ValueError("Incomplete observation run")
    observed = {}
    for key, counts in report["observations"].items():
        direction, number = key.split(":")
        if direction != "GC" or number in {"1", "2"}:
            continue
        if not counts or min(counts.values()) <= 0 or counts.keys() - {"exact", "field_order"}:
            raise ValueError(f"Unverified response {key}: {sorted(counts)}")
        observed[int(number)] = counts
    candidates = {number for number, row in rows.items() if row["outbound_sites"]}
    extras = {MEMBER_LIST, UPDATE_AUTHORITY} if guild_fixture else set()
    expected = candidates | extras
    if expected != observed.keys():
        raise ValueError(
            f"Missing replies {sorted(expected - observed.keys())}, unexpected replies {sorted(observed.keys() - expected)}"
        )
    totals = dict(sum((Counter(observed[number]) for number in candidates), Counter()))
    if extras:
        totals["guild_fixture"] = {number: observed[number] for number in sorted(extras)}
    return totals


def observed_field_index(report):
    """Trace each observed declaration to its distinct top-level messages.

    Args:
        report: Local TCP observations with the numeric paths from --global-fields.

    Returns:
        Mapping from type and field number to sorted originating message numbers.

    Raises:
        ValueError: A path or message is inconsistent with a stable numeric observation.
    """
    sources = defaultdict(set)
    if not report.get("field_paths"):
        raise ValueError("Collect paths with --global-fields")
    for key, paths in report["field_paths"].items():
        direction, raw = key.split(":")
        number = int(raw)
        root = COMMANDS.get(number)
        counts = report["observations"].get(key, {})
        if number == 10002 or not root or root.name != f"{direction}_{raw}":
            raise ValueError("Ineligible field source")
        if not any(counts.get(code, 0) > 0 for code in ("exact", "field_order")):
            raise ValueError("No stable observation")
        if not paths or any(not isinstance(path, list) or not path for path in paths):
            raise ValueError("Missing tag path")
        parents = {(): root}
        for path in sorted(paths, key=len):
            if any(type(tag) is not int for tag in path):
                raise ValueError("Expected numeric tags")
            parent = parents.get(tuple(path[:-1]))
            field = parent.fields_by_number.get(path[-1]) if parent else None
            if field is None or tuple(path) in parents:
                raise ValueError(f"Unknown, incomplete or duplicate field path for {key}")
            parents[tuple(path)] = field.message_type
            sources[f"{parent.name}.{field.number}"].add(number)
    return {field: sorted(codes) for field, codes in sorted(sources.items())}


def summary(rows):
    """Count overlapping evidence sets separately for each direction."""
    totals = {}
    for direction in ("CG", "GC"):
        items = [r for r in rows.values() if r["direction"] == direction]
        routes = [r for r in items if r["route"]]
        totals[direction] = dict(
            commands=len(items),
            empty_models=sum(not r["fields"] for r in items),
            literal_tests=sum(bool(r["literal_test_sites"]) for r in items),
            fixtures=sum(bool(r["cases"]) for r in items),
            cases=dict(sum((Counter(r["cases"]) for r in items), Counter())),
            routes=len(routes),
            routes_with_fixtures=sum(bool(r["cases"]) for r in routes),
            routes_with_profiles=sum(bool(r["profile_source"]) for r in routes),
            routes_without_stored_examples=[
                number
                for number, r in rows.items()
                if r["direction"] == direction and r["route"] and not r["profile_source"] and not r["cases"]
            ],
            routes_with_literal_tests=sum(bool(r["literal_test_sites"]) for r in routes),
        )
    totals["CG"]["profile_checks"] = {
        key: sum(row[key] is not None for row in rows.values())
        for key in ("expected_reply", "expected_refusal", "expected_state")
    }
    totals["GC"]["distinct_profile_responses"] = len(
        {row[key] for row in rows.values() for key in ("expected_reply", "expected_refusal") if row[key] is not None}
    )
    totals["GC"]["additional_scenario_responses"] = sum(bool(r["scenario_source"]) for r in rows.values())
    totals["GC"]["outbound_candidates"] = sum(bool(r["outbound_sites"]) for r in rows.values())
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write per-number counts without message bodies")
    parser.add_argument("--indirect", type=Path, help="List dynamic send expressions for manual review")
    parser.add_argument(
        "--observations", type=Path, help="Require a complete --global-outbound audit with --global-report-order"
    )
    parser.add_argument("--guild-fixture", action="store_true", help="Require additional guild exercise responses")
    parser.add_argument("--field-index", type=Path, help="Map each observed numeric field to the commands carrying it")
    options = parser.parse_args()
    if options.field_index and not options.observations:
        parser.error("--field-index requires --observations")
    if options.guild_fixture and not options.observations:
        parser.error("--guild-fixture requires --observations")
    indirect = {}
    data = inventory(indirect=indirect)
    output = options.output
    if options.indirect:
        options.indirect.write_text(json.dumps(indirect, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    totals = summary(data)
    if options.observations:
        report = json.loads(options.observations.read_text(encoding="utf-8"))
        totals["GC"]["observed"] = validate_observations(data, report, guild_fixture=options.guild_fixture)
        if "request_variations" in report:
            reviewed = json.loads(Path(__file__).with_name("inbound_review.json").read_text(encoding="utf-8"))
            totals["CG"]["observed"] = validate_requests(data, report, reviewed)
        if options.field_index:
            index = observed_field_index(report)
            totals["observed_fields"] = len(index)
            options.field_index.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    if output:
        output.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(totals, indent=2))
