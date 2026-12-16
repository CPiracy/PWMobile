"""Group the complete catalog into review batches without seeding a player inventory."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path


def plan(rows, policy):
    """Select one review route per item using the configured source order.

    Args:
        rows: Catalog rows with optional start-profile evidence.
        policy: Ordered route names mapped to ItemSourceLogic row IDs.

    Returns:
        Counts and disjoint batches by source, category and required level.

    Raises:
        ValueError: A route is ambiguous, refers to resale or repeats an item.
    """
    used = {3, 6}
    reserved = {"missing", "excluded", "reachable", "verify_reference", "no_primary_rule"}
    for route, keys in policy.items():
        if not route or route in reserved or not isinstance(keys, list) or not keys:
            raise ValueError(f"Invalid source rule {route!r}")
        for key in keys:
            if type(key) is not int or key <= 0 or key in used:
                raise ValueError(f"Invalid, duplicate or resale source {key!r}")
            used.add(key)
    counts, batches, seen = Counter(), defaultdict(list), set()
    for row in rows:
        item = row["item_id"]
        if item in seen:
            raise ValueError(f"Duplicate catalog item {item}")
        seen.add(item)
        route = row.get("availability", {}).get("status", "unreviewed")
        if route == "unreviewed":
            group = row.get("source_group", {})
            limited = {entry["logic_id"] for entry in group.get("limited", [])}
            sources = set(group.get("logic_ids", [])) - limited
            if row["status"] == "referenced":
                route = "verify_reference"
            else:
                route = next((name for name, keys in policy.items() if not sources.isdisjoint(keys)), "no_primary_rule")
        counts[route] += 1
        batches[route, row["class_id"], row["subclass_id"], row["min_level"]].append(item)
    return {"counts": dict(counts), "groups": [
        {"route": route, "class_id": kind, "subclass_id": subtype, "min_level": level, "item_ids": sorted(ids)}
        for (route, kind, subtype, level), ids in sorted(batches.items())
    ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "policy", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = plan(json.loads(args.catalog.read_bytes())["items"], json.loads(args.policy.read_bytes()))
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(result, output, ensure_ascii=False, sort_keys=True)
        output.write("\n")
