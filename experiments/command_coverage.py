"""Compare an external Global client type listing with local request evidence."""

import argparse
from collections import Counter
import ast
import inspect
import json
from pathlib import Path
import re
import textwrap

import global_game


ROOT = Path(__file__).resolve().parent


def client_commands(dump):
    """Join outgoing wrappers, IDs and backing fields by exact client type name.

    Args:
        dump: Local text listing of client types.

    Returns:
        Mapping of request names to optional IDs, wrappers and declared fields.
        Missing payload declarations differ from empty payloads.
    """
    ids = {}
    wrappers = set()
    fields = {}
    active = None
    for line in dump.splitlines():
        line = line.strip()
        if line.startswith("public const MessageID PACKETID_CG_"):
            name, number = line.removeprefix("public const MessageID PACKETID_").split(" = ")
            value = int(number.rstrip(";"))
            if name in ids and ids[name] != value:
                raise ValueError(f"Conflicting IDs for {name}")
            ids[name] = value
        elif line.startswith("public class CG_"):
            name = line.split()[2]
            if name.endswith("_PAK") and ": ProtoPacket" in line:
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


def literal_sends(paths):
    """Find literal message numbers sent by tests without inferring success.

    Args:
        paths: Python test files.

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
                result.setdefault(node.args[0].value, []).append(f"{path.name}:{node.lineno}")
    return result


def inventory(commands, sites, sends, fixtures, variants=None):
    """Join independent sources without assigning gameplay completion.

    Args:
        commands: Client command metadata indexed by name.
        sites: Line numbers of dispatch comparisons by request ID.
        sends: Locations of test sends by numeric ID.
        fixtures: Protocol examples indexed by decimal string.
        variants: Reviewed case outcomes and related issue numbers.

    Yields:
        One JSON-compatible record per command.
    """
    variants = variants or {}
    for key, review in variants.items():
        packet = fixtures.get(key, {})
        if "unrouted" in review["cases"].values() and int(key) in sites:
            raise ValueError(f"Review the new dispatch route for {key}")
        if (packet.get("direction") != "client_to_server"
                or not review["cases"].keys() <= packet["cases"].keys()
                or not set(review["cases"].values()) <= {"local", "rejected", "partial", "unrouted"}):
            raise ValueError(f"Unknown request, case or outcome for {key}")
    for name, (number, wrapper, fields) in commands.items():
        review = variants.get(str(number), {})
        fixture = fixtures.get(str(number), {})
        if fixture.get("direction") != "client_to_server":
            fixture = {}
        yield dict(name=name, id=number, wrapper=wrapper, fields=fields,
                   dispatch_line=sites.get(number), test_send=number in sends,
                   test_sites=sorted(sends.get(number, [])), issues=review.get("issues", []),
                   variants={case: review.get("cases", {}).get(case, "unchecked")
                             for case in sorted(fixture.get("cases", {}))},
                   fixture=fixture.get("message"), cases=sorted(fixture.get("cases", {})))


def main():
    """Print a coverage summary and optionally save a local inventory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-types", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    commands = client_commands(args.client_types.read_text(encoding="utf-8-sig"))
    if not commands:
        parser.error("No client requests found")
    lines, first = inspect.getsourcelines(global_game.GameHandler.dispatch)
    sites = dispatch_sites(textwrap.dedent("".join(lines)), vars(global_game))
    fixtures = ROOT / "protocol/global_17990_payloads.json"
    variants = ROOT / "protocol/global_17990_reviews.json"
    rows = list(inventory(commands, {k: v + first - 1 for k, v in sites.items()},
                          literal_sends(ROOT.glob("test_*.py")), json.loads(fixtures.read_text(encoding="utf-8")),
                          json.loads(variants.read_text(encoding="utf-8"))))
    if args.output:
        if args.output.resolve() == args.client_types.resolve():
            parser.error("Choose an output path distinct from the input")
        args.output.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("commands", len(rows), "dispatcher IDs", len(sites))
    for key in ("id", "wrapper", "fields", "dispatch_line", "test_send", "fixture"):
        print(key, sum(r[key] is not None and r[key] is not False for r in rows))
    print("reviewed commands", sum(bool(r["issues"]) for r in rows))
    print("variants", dict(Counter(v for r in rows for v in r["variants"].values())))
    print("request cases", sum(len(r["cases"]) for r in rows))
    print("dispatch and literal send", sum(bool(r["dispatch_line"] and r["test_send"]) for r in rows))


if __name__ == "__main__":
    main()
