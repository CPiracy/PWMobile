#!/usr/bin/env python3
"""Compare the names and assignments in two Il2CppDumper MessageID enums."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re


ENUM = re.compile(r"(?:internal|public) enum MessageID\b")
ENTRY = re.compile(r"public const MessageID (PACKETID_(?:CG|GC)_[A-Za-z0-9_]+) = (-?\d+);")


def load_ids(path):
    with path.open(encoding="utf-8-sig") as dump:
        for line in dump:
            if ENUM.match(line):
                break
        else:
            raise ValueError(f"{path}: MessageID enum not found")
        entries = {}
        for line in dump:
            if line.strip() == "}":
                break
            match = ENTRY.fullmatch(line.strip())
            if match:
                name, value = match.groups()
                if name in entries:
                    raise ValueError(f"{path}: duplicate MessageID name")
                entries[name] = int(value)
        else:
            raise ValueError(f"{path}: incomplete MessageID enum")
    if not entries:
        raise ValueError(f"{path}: no CG or GC entries")
    return entries


def names_by_id(entries):
    names = defaultdict(set)
    for name, value in entries.items():
        names[value].add(name)
    return names


def compare(left, right):
    left_numbers, right_numbers = names_by_id(left), names_by_id(right)
    shared = left.keys() & right.keys()
    same = sum(left[name] == right[name] for name in shared)
    return {
        "first_names": len(left),
        "second_names": len(right),
        "shared_names": len(shared),
        "shared_names_same_id": same,
        "shared_names_changed_id": len(shared) - same,
        "first_only_names": len(left.keys() - right.keys()),
        "second_only_names": len(right.keys() - left.keys()),
        "shared_numeric_ids_with_different_names": sum(
            left_numbers[value] != right_numbers[value] for value in left_numbers.keys() & right_numbers.keys()
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first_dump", type=Path)
    parser.add_argument("second_dump", type=Path)
    args = parser.parse_args()
    try:
        result = compare(load_ids(args.first_dump), load_ids(args.second_dump))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
