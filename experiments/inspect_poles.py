#!/usr/bin/env python3
"""Verify the stored structure of Android POLE v2 navigation files."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
from zipfile import BadZipFile, ZipFile

from verify_cdn_cache import CATALOGS, index_entries


HEADER = struct.Struct("<4sI4fii")
CELL = struct.Struct("<4xBB")
REGION = struct.Struct("<ii")
REGION_CELL = struct.Struct("<8xBx")
INTERVAL_BYTES = 4


def read_poles(payload):
    """Return layout counts for a complete navigation stream."""
    limit = len(payload)
    if limit < HEADER.size:
        raise ValueError("truncated POLE header")
    signature, version, step, width, depth, max_y, nx, nz = HEADER.unpack_from(payload)
    if signature != b"POLE" or version != 2:
        raise ValueError("expected POLE version 2")
    if not all(map(math.isfinite, (step, width, depth, max_y))) or step <= 0 or nx <= 0 or nz <= 0:
        raise ValueError("invalid grid dimensions or scale")

    cells = nx * nz
    offset = HEADER.size
    if cells > (limit - offset) // CELL.size:
        raise ValueError("truncated grid cells")
    populated = grid_intervals = extra_intervals = 0
    for cell in range(cells):
        if offset + CELL.size > limit:
            raise ValueError(f"truncated grid cell {cell}")
        main, extra = CELL.unpack_from(payload, offset)
        count = main + extra
        offset += CELL.size + INTERVAL_BYTES * count
        populated += count > 0
        grid_intervals += count
        extra_intervals += extra
    if offset > limit:
        raise ValueError("truncated grid intervals")

    regions = region_cells = region_intervals = 0
    while offset < limit:
        if offset + REGION.size > limit:
            raise ValueError("truncated region header")
        region, entries = REGION.unpack_from(payload, offset)
        offset += REGION.size
        if not 0 <= entries <= (limit - offset) // REGION_CELL.size:
            raise ValueError(f"invalid region cell count for region {region}")
        regions += 1
        region_cells += entries
        for _ in range(entries):
            if offset + REGION_CELL.size > limit:
                raise ValueError(f"truncated cell in region {region}")
            count, = REGION_CELL.unpack_from(payload, offset)
            offset += REGION_CELL.size + INTERVAL_BYTES * count
            region_intervals += count
        if offset > limit:
            raise ValueError(f"truncated intervals in region {region}")

    return {
        "version": version, "step": step, "world_size": [width, depth], "max_y": max_y,
        "grid": [nx, nz], "populated_cells": populated, "grid_intervals": grid_intervals,
        "extra_grid_intervals": extra_intervals, "regions": regions, "region_cells": region_cells,
        "region_intervals": region_intervals,
    }


def record_poles(entries, payloads, name, payload):
    digest = hashlib.sha256(payload).hexdigest()
    if digest not in payloads:
        payloads[digest] = {"size": len(payload), **read_poles(payload)}
    entries[name] = digest


def audit(apk_path, profiles):
    sources, payloads, errors = {"APK": {}}, {}, {}
    with ZipFile(apk_path) as apk:
        for member in apk.infolist():
            if not member.filename.casefold().endswith(".poles"):
                continue
            try:
                record_poles(sources["APK"], payloads, member.filename, apk.read(member))
            except (BadZipFile, ValueError) as error:
                errors[f"APK/{member.filename}"] = str(error)

    for label, root in profiles.items():
        root = root.resolve(strict=True)
        for package, index_name in CATALOGS:
            source = f"{label}/{package}"
            entries = sources[source] = {}
            for name, metadata in index_entries((root / package / index_name).read_bytes()):
                if name.suffix.casefold() != ".poles":
                    continue
                try:
                    path = (root / package / name).resolve(strict=True)
                    if not path.is_relative_to(root / package):
                        raise ValueError("path points outside the package")
                    payload = path.read_bytes()
                    md5 = hashlib.md5(payload, usedforsecurity=False).hexdigest()
                    if len(payload) != metadata["size"] or md5 != metadata["md5"].lower():
                        raise ValueError("size or MD5 differs from publisher index")
                    record_poles(entries, payloads, name.as_posix(), payload)
                except (OSError, ValueError) as error:
                    errors[f"{source}/{name.as_posix()}"] = str(error)
    return {"apk": apk_path.name, "sources": sources, "payloads": payloads, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="original Android APK")
    parser.add_argument("--profile", metavar=("NAME", "DIR"), nargs=2, action="append", default=[],
                        help="local ASTC or PVRETC directory with the three resource packages")
    args = parser.parse_args()
    profiles = {name: Path(path) for name, path in args.profile}
    if len(profiles) != len(args.profile) or not profiles.keys() <= {"ASTC", "PVRETC"}:
        parser.error("specify each of ASTC and PVRETC at most once")
    report = audit(args.apk, profiles)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
