"""Verify the documented Global v7 acceptance IDs against a numeric client catalog."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath

INDEX = Path(__file__).resolve().parents[1] / "research" / "quest-server-acceptance-306.json"
METHODS = {
    "asserted_native",
    "fixed_native_receipt",
    "mixed_tcp_and_mounted_handler",
    "mounted_handler",
    "server_event_in_successful_run",
    "tcp",
    "turn_in",
}
PROFILES = {"historical", "linked-r5"}
RANGE = re.compile(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?")


def read_json(path):
    """Read the UTF-8 numerical export or acceptance index."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def server_ids(catalog):
    """Read server IDs from a catalog keyed by ID with Boolean client flags."""
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError("Catalog must be a non-empty object keyed by quest ID")
    ids = set()
    for key, row in catalog.items():
        if not (RANGE.fullmatch(key) and key.isdecimal() and isinstance(row, dict) and type(row.get("client")) is bool):
            raise ValueError(f"Invalid catalog entry: {key}")
        if row["client"] is False:
            ids.add(int(key))
    return ids


def id_ranges(expression):
    """Expand comma-separated single IDs and inclusive ranges."""
    if not isinstance(expression, str):
        raise ValueError("Index group IDs must be a range string")
    for term in expression.split(","):
        match = RANGE.fullmatch(term)
        if match is None:
            raise ValueError(f"Invalid ID range: {term}")
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if last < first:
            raise ValueError(f"Invalid ID range: {term}")
        yield range(first, last + 1)


def index_counts(index):
    """Count occurrences and profile coverage for auditable receipt groups."""
    if not isinstance(index, dict) or index.get("version") != 1 or not isinstance(index.get("groups"), list):
        raise ValueError("Expected an acceptance index with version 1 and a list of groups")
    totals = Counter()
    by_profile = Counter()
    for row in index["groups"]:
        if not isinstance(row, dict) or row.get("method") not in METHODS or row.get("profile") not in PROFILES:
            raise ValueError("Index group must identify a supported method and profile")
        source = row.get("source")
        if not isinstance(source, str) or not source or "\\" in source or ":" in source:
            raise ValueError("Index sources must use archive-relative paths")
        path = PurePosixPath(source)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Index sources must use archive-relative paths")
        for interval in id_ranges(row.get("ids")):
            totals.update(interval)
            by_profile[row["profile"]] += len(interval)
    return totals, by_profile


def mounted_server_ids(root):
    """Classify a locally mounted catalog with the normal CDN reader."""
    from pwm.config.mission_catalog import read_mission_links

    links = read_mission_links(root)
    if not links:
        raise ValueError(f"No mission links found in {root}")
    return {key for key, (client, _, _) in links.items() if client is False}


def main():
    """Compare exact membership and reject duplicates, invalid rows and missing IDs."""
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--catalog", type=Path, help="Local numerical evidence.json with client flags")
    inputs.add_argument("--cdn-root", type=Path, help="Directory holding the locally mounted CDN tables")
    parser.add_argument("--index", type=Path, default=INDEX, help="Acceptance index to verify")
    args = parser.parse_args()
    try:
        catalog = server_ids(read_json(args.catalog)) if args.catalog else mounted_server_ids(args.cdn_root)
        totals, by_profile = index_counts(read_json(args.index))
    except (OSError, ValueError, TypeError) as error:
        parser.exit(2, f"{error}\n")
    errors = (
        ("Duplicate server IDs in index", {key for key, count in totals.items() if count > 1}),
        ("Missing server IDs", catalog - totals.keys()),
        ("Unknown or client-only IDs", totals.keys() - catalog),
    )
    if messages := [f"{label}: {', '.join(map(str, sorted(ids)))}" for label, ids in errors if ids]:
        parser.exit(2, "\n".join(messages) + "\n")
    print(
        f"Covered {len(catalog)} server IDs ({by_profile['historical']} historical, "
        f"{by_profile['linked-r5']} on linked-r5)"
    )


if __name__ == "__main__":
    main()
