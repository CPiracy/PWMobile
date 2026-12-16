#!/usr/bin/env python3
"""Probe one-unit backpack grants for a local Global CommonItem catalog."""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from pwm.game.global_inventory import (
    BACKPACK,
    BAG_SCHEMA,
    add_items,
    item_message,
    load_bag,
    parse_bag,
    positive_item_integer,
)
from pwm.protocol.global_wire import scalar_fields


def audit_catalog(stream, database, selected=None):
    """Test one isolated grant per catalog entry using the production Bag code.

    Args:
        stream: Open CommonItem TSV stream positioned at its header.
        database: New scratch SQLite database with no application data.
        selected: Optional item object from an existing --game-bag profile.

    Yields:
        A result for each item ID in source order without retaining the catalog.

    Raises:
        ValueError: The catalog header or an item row is invalid or duplicated.
        RuntimeError: Storage and the serialized slot update disagree.
    """
    rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
    fields = rows.fieldnames or ()
    if len(set(fields)) != len(fields) or not {"Id", "MaxStackSize"}.issubset(fields):
        raise ValueError("Invalid CommonItem columns")
    database.execute("PRAGMA foreign_keys = ON")
    database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
    database.execute("INSERT INTO global_roles VALUES (1)")
    database.execute(BAG_SCHEMA)
    database.execute("CREATE TABLE seen (item_id TEXT PRIMARY KEY) WITHOUT ROWID")
    for row in rows:
        key = row["Id"]
        if None in row or key is None or row["MaxStackSize"] is None:
            raise ValueError(f"Incomplete CommonItem row at line {rows.line_num}")
        if key == "INT" or key.startswith("#"):
            continue
        if not key.isascii() or not key.isdecimal() or str(int(key)) != key:
            raise ValueError(f"Invalid CommonItem ID {key!r} at line {rows.line_num}")
        item_id, max_stack = int(key), int(row["MaxStackSize"])
        try:
            database.execute("INSERT INTO seen VALUES (?)", (key,))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Duplicate CommonItem ID {key}") from exc
        if not positive_item_integer(item_id):
            status = "invalid_item_id"
        elif not positive_item_integer(max_stack):
            status = "invalid_max_stack"
        else:
            status = "stored" if probe_grant(database, item_id, max_stack) else "grant_refused"
        result = {"item_id": item_id, "max_stack": max_stack, "status": status}
        if selected is not None:
            result["profile_selects_id"] = key in selected
        yield result


def probe_grant(database, item_id, max_stack):
    """Check that a one-unit grant persists and sends a matching slot update.

    Args:
        database: Scratch database with a Bag and an empty test role.
        item_id: Valid positive item ID.
        max_stack: Stack limit from the item catalog row.

    Returns:
        Whether the real grant succeeded in the empty test Bag.

    Raises:
        RuntimeError: The grant, saved row and decoded update disagree.
    """
    profile = parse_bag({"slots": 1, "items": {str(item_id): {"max_stack": max_stack, "bound": False}}})
    database.execute("SAVEPOINT item_probe")
    try:
        changed = add_items(database, 1, profile, item_id, 1)
        if changed is None:
            return False
        saved = load_bag(database, 1)
        if changed != saved or saved.keys() != {0}:
            raise RuntimeError(f"Unexpected saved Bag slots for item {item_id}")
        stack = saved[0]
        update = dict(scalar_fields(item_message(0, stack), wire_types={1: 0, 2: 0, 3: 2, 4: 0}))
        item = dict(scalar_fields(update.pop(3), wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
        if update != {1: BACKPACK, 2: 0, 4: 0} or item != {1: item_id, 2: stack.guid, 3: 0, 4: 1}:
            raise RuntimeError(f"Unexpected Bag slot update for item {item_id}")
        return True
    finally:
        database.execute("ROLLBACK TO item_probe")
        database.execute("RELEASE item_probe")


def main():
    """Write a new newline-delimited report and print totals."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--common-items", type=Path, required=True, help="Local CommonItem_JD.txt")
    parser.add_argument("--output", type=Path, required=True, help="New local JSONL report")
    parser.add_argument("--active-bag", type=Path, help="Existing --game-bag JSON for ID selection comparison")
    args = parser.parse_args()
    selected = None
    if args.active_bag is not None:
        selected = json.loads(args.active_bag.read_text(encoding="utf-8-sig"))["items"]
        if not isinstance(selected, dict):
            parser.error("--active-bag must have an items object")
    totals = Counter()
    with (
        TemporaryDirectory(dir=args.output.parent) as scratch,
        closing(sqlite3.connect(Path(scratch) / "catalog.sqlite")) as database,
        args.common_items.open(encoding="utf-8-sig", newline="") as stream,
        args.output.open("x", encoding="utf-8", newline="\n") as report,
    ):
        for result in audit_catalog(stream, database, selected):
            totals[result["status"]] += 1
            if selected is not None:
                totals["selected" if result["profile_selects_id"] else "not_selected"] += 1
            report.write(json.dumps(result) + "\n")
    print(json.dumps(dict(sorted(totals.items()))))


if __name__ == "__main__":
    main()
