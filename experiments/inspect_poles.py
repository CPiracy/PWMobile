#!/usr/bin/env python3
"""Verify the stored structure of Android POLE v2 navigation files."""

import argparse
from array import array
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
REGION_CELL = struct.Struct("<4xhhBx")
INTERVAL_TOP = struct.Struct("<H")
INTERVAL = struct.Struct("<HH")
INTERVAL_BYTES = 4
WIRE_HEIGHT = struct.Struct("<f")


def wire_height(value):
    """Round a map height to the precision of a movement coordinate."""
    return WIRE_HEIGHT.unpack(WIRE_HEIGHT.pack(value))[0]


def wire_interval(low, high):
    """Include the float32 representations of both closed height limits."""
    return min(low, wire_height(low)), max(high, wire_height(high))


def read_poles(payload, *, cell_offsets=None, populated_region_cells=None):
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
        if cell_offsets is not None:
            cell_offsets.append(offset)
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
            x, z, count = REGION_CELL.unpack_from(payload, offset)
            if count and populated_region_cells is not None:
                populated_region_cells.add((x, z))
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


class PoleGrid:
    """Check positions against the base intervals of a POLE v2 grid."""

    def __init__(self, payload):
        self.payload = payload
        self.offsets = array("Q")
        self.region_cells = set()
        layout = read_poles(payload, cell_offsets=self.offsets, populated_region_cells=self.region_cells)
        self.step = layout["step"]
        self.width, self.depth = layout["world_size"]
        self.nx, self.nz = layout["grid"]

    def cell_at(self, x, z):
        if not (0 <= x < self.width and 0 <= z < self.depth):
            return None
        ix, iz = int(x / self.step), int(z / self.step)
        return (ix, iz) if ix < self.nx and iz < self.nz else None

    def surfaces_at(self, x, z):
        """Return the upper edges of the base intervals in a grid cell."""
        cell = self.cell_at(x, z)
        if cell is None:
            return ()
        ix, iz = cell
        offset = self.offsets[ix * self.nz + iz]
        main, _ = CELL.unpack_from(self.payload, offset)
        return tuple(INTERVAL_TOP.unpack_from(self.payload, offset + CELL.size + index * INTERVAL_BYTES)[0] / 100
                     for index in range(main))

    def in_water(self, position):
        """Check whether the position lies in a supported water layer."""
        x, y, z = position
        return any(bed <= y <= surface for bed, surface in self.water_layers(x, z))

    def water_layers(self, x, z):
        """Split water at solid spans and include each wet boundary at wire precision."""
        cell = self.cell_at(x, z)
        if cell is None:
            return
        ix, iz = cell
        header = self.offsets[ix * self.nz + iz]
        main, water = CELL.unpack_from(self.payload, header)
        start = header + CELL.size
        if not water:
            return
        solids = sorted(INTERVAL.unpack_from(self.payload, start + index * INTERVAL_BYTES)[::-1]
                        for index in range(main))
        for index in range(main, main + water):
            surface, bed = INTERVAL.unpack_from(self.payload, start + index * INTERVAL_BYTES)
            for bottom, top in solids:
                if bottom > surface:
                    break
                if top <= bed or top <= bottom:
                    continue
                if bottom > bed:
                    yield wire_interval(bed / 100, bottom / 100)
                bed = top
            if bed <= surface:
                yield wire_interval(bed / 100, surface / 100)

    def on_ground_or_water(self, position):
        """Accept a position supported by the ground or a water interval."""
        return self.on_surface(position) or self.in_water(position)

    def resolve_entry(self, position):
        """Resolve an unconditional base surface using the original entry hint."""
        if not isinstance(position, (list, tuple)) or len(position) != 3 or not all(
            type(value) in (float, int) and abs(value) <= 1e7 for value in position
        ):
            raise ValueError("Invalid map entry coordinates")
        x, y, z = position
        cell = self.cell_at(x, z)
        if cell is None:
            raise ValueError("Entry is outside the navigation grid")
        ix, iz = cell
        _, extra = CELL.unpack_from(self.payload, self.offsets[ix * self.nz + iz])
        if extra or (2 * ix + 1, 2 * iz + 1) in self.region_cells:
            raise ValueError("Entry has additional navigation intervals")
        heights = set(self.surfaces_at(x, z))
        if not heights:
            raise ValueError("Entry cell has no base surface")
        if len(heights) != 1:
            hint = struct.pack("<f", y)
            heights = {height for height in heights if struct.pack("<f", height) == hint}
            if len(heights) != 1:
                raise ValueError("Entry cell has multiple base surfaces without an exact height match")
        height, = heights
        low, high = wire_interval(height - self.step, height + self.step)
        if not low <= y <= high:
            raise ValueError("Entry hint differs from the base surface by more than one grid step")
        return x, height, z

    def base_surface(self, x, z):
        """Return the lowest base surface height, if present."""
        return min(self.surfaces_at(x, z), default=None)

    def allows_walk(self, position):
        """Allow positions at or above the lowest base surface, with one cell of tolerance."""
        x, y, z = position
        floor = self.base_surface(x, z)
        return floor is not None and math.isfinite(y) and y >= wire_interval(floor - self.step, floor)[0]

    def ground_layers(self, x, z):
        """Yield the supported height interval around each ground surface."""
        for height in self.surfaces_at(x, z):
            yield wire_interval(height - self.step, height + self.step)

    def on_surface(self, position):
        """Check whether a position is within one cell of a base surface height."""
        x, y, z = position
        return any(low <= y <= high for low, high in self.ground_layers(x, z))

    def supports_grounded_move(self, start, end, *, allow_swim=False):
        """Check a straight movement segment for continuous ground or water contact."""
        supported = self.on_ground_or_water if allow_swim else self.on_surface
        if not supported(start) or not supported(end):
            return False
        dx, dy, dz = (target - origin for origin, target in zip(start, end))
        span = max(abs(dx), abs(dz), abs(dy) if allow_swim else 0)
        steps = max(1, math.ceil(span / self.step * 2))
        if abs(dy) > self.step * steps:
            return False
        x, y, z = start
        boundaries = {0.0, 1.0}
        for origin, delta in ((x, dx), (z, dz)):
            if not delta:
                continue
            endpoint = origin + delta
            first = math.floor(min(origin, endpoint) / self.step) + 1
            last = math.ceil(max(origin, endpoint) / self.step) - 1
            for index in range(first, last + 1):
                fraction = (index * self.step - origin) / delta
                if 0 < fraction < 1:
                    boundaries.add(fraction)
        ordered = sorted(boundaries)
        for left, right in zip(ordered, ordered[1:]):
            middle = (left + right) / 2
            cx, cz = x + dx * middle, z + dz * middle
            low, high = sorted((wire_height(y + dy * left), wire_height(y + dy * right)))
            layers = list(self.ground_layers(cx, cz))
            if allow_swim:
                layers.extend(self.water_layers(cx, cz))
            for bottom, top in sorted(layers):
                if bottom > low:
                    return False
                if top >= high:
                    break
                low = max(low, top)
            else:
                return False
        return True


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
