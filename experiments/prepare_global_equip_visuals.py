#!/usr/bin/env python3
"""Export equipment visual IDs from the local Global APK for the laboratory server."""

import argparse
import csv
from pathlib import Path
from zipfile import ZipFile

from inspect_dungeon_catalog import read_table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--dump", type=Path, required=True, help="Matching IL2CPP dump.cs")
    parser.add_argument("--output", type=Path, required=True, help="Destination EquipAttr_JD.txt")
    args = parser.parse_args()

    import UnityPy

    from probe_resources import BUNDLE_PATH

    with ZipFile(args.apk) as archive:
        tables = UnityPy.load(archive.read(BUNDLE_PATH))
    schema = args.dump.read_text(encoding="utf-8-sig")
    equipment, _ = read_table(tables, schema, "EquipAttr", "JD")
    visuals, _ = read_table(tables, schema, "ItemVisual", "JD")
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("Id", "VisualId"))
        for item, row in sorted(equipment.items()):
            visual = row["m_VisualId"]
            if visual > 0 and visual in visuals:
                writer.writerow((item, visual))


if __name__ == "__main__":
    main()
