"""Compare an external Global client type listing with local request evidence."""

import argparse
from collections import Counter
import ast
import inspect
import json
from pathlib import Path
import re
import textwrap

from pwm.game import global_game
from guild_authority_fixture import GuildAuthorityHandler


ROOT = Path(__file__).resolve().parent


def client_commands(dump, *, prefix="CG_"):
    """Join wrappers or handlers, IDs and backing fields by exact client type name.

    Args:
        dump: Local text listing of client types.
        prefix: CG_ for requests or GC_ for responses.

    Returns:
        Mapping of names to optional IDs, wrapper or handler presence and fields.
        Missing payload declarations differ from empty payloads.
    """
    ids = {}
    wrappers = set()
    fields = {}
    active = None
    for line in dump.splitlines():
        line = line.strip()
        if line.startswith("public const MessageID PACKETID_" + prefix):
            name, number = line.removeprefix("public const MessageID PACKETID_").split(" = ")
            value = int(number.rstrip(";"))
            if name in ids and ids[name] != value:
                raise ValueError(f"Conflicting IDs for {name}")
            ids[name] = value
        elif line.startswith("public class " + prefix):
            name = line.split()[2]
            if prefix == "GC_" and name.endswith("_Handler"):
                wrappers.add(name.removesuffix("_Handler"))
            elif name.endswith("_PAK") and ": ProtoPacket" in line:
                wrappers.add(name.removesuffix("_PAK"))
            else:
                active = name
                fields[active] = []
        elif active and line == "}":
            active = None
        elif active and line.startswith("private "):
            match = re.match(r"private (.+?) m_(?!isHave_)(\w+);", line)
            if match:
                fields[active].append(" ".join(match.groups()))
    return {name: (ids.get(name), name in wrappers, fields.get(name))
            for name in sorted(ids.keys() | wrappers)}


def validate_directions(commands, responses, fixtures):
    """Check that each fixture has one unambiguous source in this client build.

    Args:
        commands: Outgoing command types.
        responses: Incoming message types.
        fixtures: Local packet examples by decimal message number.

    Raises:
        ValueError: A number is ambiguous, missing or assigned to the wrong direction.
    """
    sources = {}
    for direction, packets in (("client_to_server", commands), ("server_to_client", responses)):
        for name, (number, _, _) in packets.items():
            if number is None:
                continue
            if number in sources:
                raise ValueError(f"Ambiguous message {number}: {sources[number][1]} and {name}")
            sources[number] = direction, name
    for key, packet in fixtures.items():
        if int(key) not in sources or sources[int(key)][0] != packet["direction"]:
            raise ValueError(f"Unknown message or wrong direction for {key}")


def dispatch_sites(source, names):
    """Locate positive request comparisons in the server dispatcher.

    Args:
        source: Source of the dispatcher function.
        names: Server module globals containing constants and ID groups.

    Returns:
        First matching line per numeric request, relative to the function.
    """
    sites = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Compare) or not isinstance(node.left, ast.Name):
            continue
        if node.left.id != "message" or not isinstance(node.ops[0], (ast.Eq, ast.In)):
            continue
        right = node.comparators[0]
        for term in getattr(right, "elts", [right]):
            if isinstance(term, ast.Attribute):
                value = getattr(names[term.value.id], term.attr)
            elif isinstance(term, ast.Name):
                value = names[term.id]
            else:
                value = ast.literal_eval(term)
            for number in [value] if isinstance(value, int) else value:
                sites[number] = min(sites.get(number, node.lineno), node.lineno)
    return sites


def literal_sends(paths, example_sites=None):
    """Find literal message numbers sent by tests without inferring success.

    Args:
        paths: Python test files.
        example_sites: Optional output mapping for direct example sends by ID and case.

    Returns:
        Locations of explicit send calls grouped by numeric request ID.
    """
    result = {}
    for path in paths:
        source = path.read_text(encoding="utf-8-sig")
        if ".send(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "send" and node.args
                    and isinstance(node.args[0], ast.Constant) and type(node.args[0].value) is int):
                number = node.args[0].value
                location = f"{path.name}:{node.lineno}"
                result.setdefault(number, []).append(location)
                if example_sites is None or len(node.args) != 2:
                    continue
                match node.args[1]:
                    case ast.Call(func=ast.Name(id="example_body"), keywords=[],
                                  args=[ast.Constant(value=int(key)), ast.Constant(value=str(case_name))]) if key == number:
                        example_sites.setdefault(number, {}).setdefault(case_name, []).append(location)
    return result


def literal_response_checks(paths):
    """Locate direct comparisons of received bytes with a named response example.

    Args:
        paths: Python test files.

    Returns:
        Source locations by literal response number and example name.
    """
    checks = {}
    for path in paths:
        source = path.read_text(encoding="utf-8-sig")
        if "take_body" not in source or "example_body" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            match node:
                case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr="assertEqual"), args=[
                    ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr="take_body"),
                             args=[_, ast.Constant(value=int(number))], keywords=[]),
                    ast.Call(func=ast.Name(id="example_body"), keywords=[],
                             args=[ast.Constant(value=int(key)), ast.Constant(value=str(name))]),
                ]) if number == key:
                    checks.setdefault(number, {}).setdefault(name, []).append(f"{path.name}:{node.lineno}")
    return checks


def has_research_heading(link):
    """Check a local evidence link to a simple Markdown section heading."""
    filename, _, anchor = link.partition("#")
    if not anchor or not re.fullmatch(r"[a-z0-9-]+[.]md", filename):
        return False
    path = ROOT.parent / "research" / filename
    if not path.is_file():
        return False
    headings = re.findall(r"^#{1,6} (.+)$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return any(title.lower().replace(" ", "-") == anchor for title in headings)


def inventory(commands, sites, sends, fixtures, variants=None, *, example_sites=None):
    """Join independent sources without assigning gameplay completion.

    Args:
        commands: Client command metadata indexed by name.
        sites: Line numbers of dispatch comparisons by request ID.
        sends: Locations of test sends by numeric ID.
        fixtures: Protocol examples indexed by decimal string.
        variants: Reviewed case outcomes and related issue numbers.
        example_sites: Direct test references from literal_sends.

    Yields:
        One JSON-compatible record per command.
    """
    variants = variants or {}
    known = {str(number) for number, _, _ in commands.values() if number is not None}
    for key, review in variants.items():
        scope = review.get("scope", "gameplay")
        if key not in known or scope not in {"gameplay", "service", "unavailable", "deferred"}:
            raise ValueError(f"Unknown command or scope for {key}")
        if any(not re.fullmatch(r"[1-9]\d*[.][1-9]\d*", ref) for ref in review.get("criteria", [])):
            raise ValueError(f"Invalid criterion for {key}")
        cases = review.get("cases", {})
        packet = fixtures.get(key, {})
        for case, link in review.get("client_observations", {}).items():
            if case not in cases or not has_research_heading(link):
                raise ValueError(f"Unknown case or client evidence for {key}: {case}")
        if "unrouted" in cases.values() and int(key) in sites:
            raise ValueError(f"Review the new dispatch route for {key}")
        if cases and (packet.get("direction") != "client_to_server"
                      or not cases.keys() <= packet["cases"].keys()
                      or not set(cases.values()) <= {"local", "rejected", "partial", "unrouted"}):
            raise ValueError(f"Unknown request, case or outcome for {key}")
    for name, (number, wrapper, fields) in commands.items():
        review = variants.get(str(number), {})
        fixture = fixtures.get(str(number), {})
        if fixture.get("direction") != "client_to_server":
            fixture = {}
        criteria = review.get("criteria", [])
        issues = set(review.get("issues", [])) | {int(ref.split(".")[0]) for ref in criteria}
        yield dict(name=name, id=number, direction="client_to_server", wrapper=wrapper, fields=fields,
                   scope=review.get("scope", "gameplay" if review else "unknown"), criteria=criteria,
                   optional_handler=GuildAuthorityHandler.__name__ if number in GuildAuthorityHandler.REQUESTS else None,
                   dispatch_line=sites.get(number), test_send=number in sends,
                   test_sites=sorted(sends.get(number, [])), issues=sorted(issues),
                   example_send_sites={case: sorted(locations)
                                       for case, locations in (example_sites or {}).get(number, {}).items()
                                       if case in fixture.get("cases", {})},
                   client_observations=review.get("client_observations", {}),
                   variants={case: review.get("cases", {}).get(case, "unchecked")
                             for case in sorted(fixture.get("cases", {}))},
                   fixture=fixture.get("message"), cases=sorted(fixture.get("cases", {})))


def evidence_counts(rows):
    """Count distinct commands separately from their reviewed request variants.

    Args:
        rows: Materialized command inventory, including commands without examples.

    Returns:
        Disjoint route counts and independent measures of missing case evidence.
    """
    main = sum(row["dispatch_line"] is not None for row in rows)
    optional_only = sum(bool(row["optional_handler"]) and row["dispatch_line"] is None for row in rows)
    outcomes = [row["variants"].values() for row in rows]
    return {
        "main": main,
        "optional_only": optional_only,
        "no_dispatch_match": len(rows) - main - optional_only,
        "matched_without_cases": sum(not row["cases"] and bool(row["dispatch_line"] or row["optional_handler"])
                                     for row in rows),
        "without_cases": sum(not row["cases"] for row in rows),
        "reviewed_commands": sum(any(value != "unchecked" for value in cases) for cases in outcomes),
        "commands_with_local_case": sum("local" in cases for cases in outcomes),
        "unchecked_cases": sum(value == "unchecked" for cases in outcomes for value in cases),
    }


def main():
    """Print a coverage summary and optionally save a local inventory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-types", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--responses-output", type=Path, help="Save the separate incoming message inventory")
    args = parser.parse_args()
    paths = [path.resolve() for path in (args.client_types, args.output, args.responses_output) if path]
    if len(set(paths)) != len(paths):
        parser.error("Choose distinct input and output paths")
    listing = args.client_types.read_text(encoding="utf-8-sig")
    commands = client_commands(listing)
    responses = client_commands(listing, prefix="GC_")
    if not commands:
        parser.error("No client requests found")
    lines, first = inspect.getsourcelines(global_game.GameHandler.dispatch)
    sites = dispatch_sites(textwrap.dedent("".join(lines)), vars(global_game))
    fixtures = json.loads((ROOT / "protocol/global_17990_payloads.json").read_text(encoding="utf-8"))
    validate_directions(commands, responses, fixtures)
    variants = ROOT / "protocol/global_17990_reviews.json"
    example_sites = {}
    tests = sorted((ROOT.parent / "prototype/tests").rglob("test_*.py"))
    sends = literal_sends(tests, example_sites)
    rows = list(inventory(commands, {k: v + first - 1 for k, v in sites.items()},
                          sends, fixtures,
                          json.loads(variants.read_text(encoding="utf-8")), example_sites=example_sites))
    if args.output:
        args.output.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    checks = literal_response_checks(tests)
    incoming = []
    for name, (number, handler, fields) in responses.items():
        packet = fixtures.get(str(number), {})
        incoming.append(dict(name=name, id=number, direction="server_to_client", client_handler=handler,
                             fields=fields, fixture=packet.get("message"), cases=sorted(packet.get("cases", {})),
                             example_check_sites={case: sorted(locations)
                                                  for case, locations in checks.get(number, {}).items()
                                                  if case in packet.get("cases", {})}))
    if args.responses_output:
        args.responses_output.write_text(json.dumps(incoming, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("response IDs", sum(r["id"] is not None for r in incoming),
          "handlers without ID", sum(r["client_handler"] and r["id"] is None for r in incoming),
          "with fixtures", sum(bool(r["fixture"]) for r in incoming),
          "response cases", sum(len(r["cases"]) for r in incoming))
    print("response examples with direct comparisons", sum(len(r["example_check_sites"]) for r in incoming))
    print("optional handler", sum(bool(r["optional_handler"]) for r in rows),
          "only optional", sum(bool(r["optional_handler"]) and not r["dispatch_line"] for r in rows))
    print("commands", len(rows), "dispatcher IDs", len(sites))
    for key in ("id", "wrapper", "fields", "dispatch_line", "test_send", "fixture"):
        print(key, sum(r[key] is not None and r[key] is not False for r in rows))
    print("scope", dict(Counter(r["scope"] for r in rows)))
    print("commands with criteria", sum(bool(r["criteria"]) for r in rows))
    print("evidence", evidence_counts(rows))
    print("variants", dict(Counter(v for r in rows for v in r["variants"].values())))
    cases = sum(len(r["cases"]) for r in rows)
    observed = sum(len(r["client_observations"]) for r in rows)
    print("request cases", cases, "client observations", observed, "without linked observation", cases - observed)
    print("dispatch and literal send", sum(bool(r["dispatch_line"] and r["test_send"]) for r in rows))


if __name__ == "__main__":
    main()
