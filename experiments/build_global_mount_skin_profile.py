#!/usr/bin/env python3
"""Export Global JD wardrobe colors for selected, class-independent mount appearances."""

import argparse
from itertools import chain
import json
from pathlib import Path
from zipfile import ZipFile

from global_item_data import read_selected_rows
from global_mount_skins import parse_mount_skin_colors
from probe_resources import BUNDLE_PATH, UnityPy, decoded_table


def build_profile(archive, schema, tables, base_ids):
    bases, _ = decoded_table(archive, schema, "FashionBase")
    textures, _ = decoded_table(archive, schema, "FashionColorTexture")
    data_ids = {}
    for base_id in base_ids:
        base = bases.get(base_id)
        if base is None:
            raise ValueError(f"Unknown FashionBase ID {base_id}")
        values = set(chain.from_iterable(value for field, value in base.items() if field != "m_Id"))
        if len(values) != 1 or min(values) < 1:
            raise ValueError(f"FashionBase {base_id} needs a separate class or sex rule")
        data_ids[base_id] = values.pop()
    parts = read_selected_rows(tables, "FashionData", ("FashionPart",), {str(data_id) for data_id in data_ids.values()})
    result = {}
    for base_id, data_id in data_ids.items():
        if parts.get(str(data_id), {}).get("FashionPart") != "7" or data_id not in textures:
            raise ValueError(f"FashionData {data_id} is missing a mount part or texture row")
        result[str(base_id)] = list(textures[data_id]["m_ColorId"])
    parse_mount_skin_colors(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--schema", type=Path, required=True, help="Matching IL2CPP dump.cs")
    parser.add_argument("--tables", type=Path, required=True, help="Global JD text table directory")
    parser.add_argument("--base-id", type=int, action="append", required=True, help="FashionBase ID to export")
    args = parser.parse_args()
    try:
        schema = args.schema.read_text(encoding="utf-8-sig")
        with ZipFile(args.apk) as apk:
            archive = UnityPy.load(apk.read(BUNDLE_PATH))
        profile = build_profile(archive, schema, args.tables, args.base_id)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(profile, indent=2))


if __name__ == "__main__":
    main()
