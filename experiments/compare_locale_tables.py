#!/usr/bin/env python3
"""Compare names, column definitions and dictionary IDs in local TSV overlays."""

import argparse
import json
from pathlib import Path


def header(path):
    with path.open(encoding="utf-8-sig") as file:
        return tuple(tuple(file.readline().rstrip("\r\n").split("\t")) for _ in range(2))


def numeric_ids(path):
    with path.open(encoding="utf-8-sig") as file:
        keys = (line.split("\t", 1)[0].strip() for line in file)
        return {int(key) for key in keys if key.isascii() and key.isdecimal()}


def compare(reference, target):
    reference_names = {file.name for file in reference.glob("*.txt") if file.is_file()}
    target_names = {file.name for file in target.glob("*.txt") if file.is_file()}
    shared = reference_names & target_names
    headers = {name: (header(reference / name), header(target / name)) for name in sorted(shared)}
    different = [name for name, (left, right) in headers.items() if left != right]
    report = {
        "reference_tables": len(reference_names),
        "target_tables": len(target_names),
        "common_filenames": len(shared),
        "same_columns_and_types": len(shared) - len(different),
        "different_columns_or_types": different,
    }
    if "MisBase_JD.txt" in shared:
        left, right = headers["MisBase_JD.txt"]
        report["MisBase_JD.txt"] = {
            "reference_columns": len(left[0]),
            "target_columns": len(right[0]),
            "reference_only_column_names": sorted(set(left[0]) - set(right[0])),
            "target_only_column_names": sorted(set(right[0]) - set(left[0])),
        }
    for name in ("StrDictionary_JD.txt", "MisDictionary_JD.txt"):
        if name in shared:
            left = numeric_ids(reference / name)
            right = numeric_ids(target / name)
            report[name] = {"reference_ids": len(left), "target_ids": len(right), "shared_ids": len(left & right)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="directory of baseline TSV files")
    parser.add_argument("target", type=Path, help="directory of TSV files to compare")
    args = parser.parse_args()
    if not args.reference.is_dir() or not args.target.is_dir():
        parser.error("both arguments must be directories")
    print(json.dumps(compare(args.reference, args.target), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
