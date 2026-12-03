#!/usr/bin/env python3
"""Verify a local Android CDN snapshot against its publisher indexes."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath


CATALOGS = (
    ("UpdateResPackage", "Update.info"),
    ("SubResPackage", "SubUpdate.info"),
    ("PufResPackage", "PufUpdate.info"),
)


def index_entries(contents):
    seen = set()
    for name, metadata in json.loads(contents, object_pairs_hook=list):
        path = PurePosixPath(name)
        if (path.parts[:1] not in (("ResData",), ("Map",)) or len(path.parts) < 2
                or ".." in path.parts or "\\" in name or ":" in name or name.casefold() in seen):
            raise ValueError(f"Invalid or duplicate resource path: {name}")
        seen.add(name.casefold())
        yield path, dict(metadata)


def check_file(path, size, md5):
    try:
        if path.stat().st_size != size:
            return "unexpected size"
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()
        if actual != md5.lower():
            return "unexpected MD5"
    except OSError as error:
        return str(error)
    return None


def check_catalog(package, index_name):
    contents = (package / index_name).read_bytes()
    stats = {"sha256": hashlib.sha256(contents).hexdigest(), "files": 0, "bytes": 0,
             "verified_files": 0, "verified_bytes": 0, "errors": {}}
    for name, meta in index_entries(contents):
        path = package.joinpath(*name.parts)
        if not path.resolve().is_relative_to(package):
            raise ValueError(f"Resource points outside {package}: {name}")
        size = meta["size"]
        stats["files"] += 1
        stats["bytes"] += size
        if error := check_file(path, size, meta["md5"]):
            stats["errors"][name.as_posix()] = error
        else:
            stats["verified_files"] += 1
            stats["verified_bytes"] += size
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directory containing the three original CDN packages")
    root = parser.parse_args().root.resolve(strict=True)
    report = {}
    for package, index_name in CATALOGS:
        package_path = (root / package).resolve(strict=True)
        if not package_path.is_relative_to(root):
            raise ValueError(f"Package points outside {root}: {package}")
        report[index_name] = check_catalog(package_path, index_name)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(any(catalog["errors"] for catalog in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
