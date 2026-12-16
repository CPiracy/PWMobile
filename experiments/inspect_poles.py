#!/usr/bin/env python3
"""Verify the stored structure of Android POLE v2 navigation files."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from pwm.game.navigation import read_poles
from verify_cdn_cache import CATALOGS, index_entries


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
