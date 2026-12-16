#!/usr/bin/env python3
"""Prepare missing Quick Deposit tables in a local Global JD directory."""

import argparse
from pathlib import Path
from zipfile import ZipFile

from pwm.game.global_depot import DEFAULT_DEPOT_SLOTS, DepotProfile
from inspect_dungeon_catalog import read_table


def export_categories(directory, groups, items):
    """Write only numeric Depot fields, preserving existing local tables.

    Args:
        directory: Existing directory used by --game-bag-data.
        groups: StorageItemGroup rows indexed by group ID.
        items: StorageItem rows indexed by item ID.

    Raises:
        ValueError: Category references or level requirements are inconsistent.
        FileExistsError: Either output table already exists.
    """
    levels = {key: row["m_LevelLimit"] for key, row in groups.items()}
    membership = {key: row["m_GroupId"] for key, row in items.items()}
    if not levels or not membership:
        raise ValueError("Both Quick Deposit tables must contain rows")
    DepotProfile(DEFAULT_DEPOT_SLOTS, frozenset(membership), {}, levels, membership)
    tables = ((directory / "StorageItemGroup_JD.txt", "LevelLimit", levels),
              (directory / "StorageItem_JD.txt", "GroupId", membership))
    created = []
    try:
        for path, column, values in tables:
            with path.open("x", encoding="utf-8", newline="\n") as output:
                created.append(path)
                output.write(f"Id\t{column}\n")
                for key, value in sorted(values.items()):
                    output.write(f"{key}\t{value}\n")
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--dump", type=Path, required=True, help="Matching dump.cs")
    parser.add_argument("--game-bag-data", type=Path, required=True, help="Existing local JD directory")
    args = parser.parse_args()

    import UnityPy
    from probe_resources import BUNDLE_PATH

    try:
        with ZipFile(args.apk) as archive:
            tables = UnityPy.load(archive.read(BUNDLE_PATH))
        schema = args.dump.read_text(encoding="utf-8-sig")
        groups, _ = read_table(tables, schema, "StorageItemGroup", "JD")
        items, _ = read_table(tables, schema, "StorageItem", "JD")
        export_categories(args.game_bag_data, groups, items)
        print(f"Quick Deposit: {len(groups)} groups, {len(items)} items")
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
