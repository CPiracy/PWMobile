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


def cn_sampled_md5(stream, size):
    digest = hashlib.md5(usedforsecurity=False)
    sample_size = 16 * 1024
    gap = 10 * 1024 ** 2
    while sample := stream.read(sample_size):
        digest.update(sample)
        after = stream.tell()
        stream.seek(min(after + gap, max(after, size - sample_size)))
    return digest.hexdigest()


def check_file(path, size, md5, *, cn=False):
    try:
        if path.stat().st_size != size:
            return "unexpected size"
        with path.open("rb") as stream:
            if cn and size >= 100 * 1024 ** 2:
                actual = cn_sampled_md5(stream, size)
            else:
                actual = hashlib.file_digest(stream, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()
        if actual != md5.lower():
            return "unexpected MD5"
    except OSError as error:
        return str(error)
    return None


def check_catalog(package, index_name, *, cn=False):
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
        if error := check_file(path, size, meta["md5"], cn=cn):
            stats["errors"][name.as_posix()] = error
        else:
            stats["verified_files"] += 1
            stats["verified_bytes"] += size
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directory containing the publisher indexes and resource files")
    parser.add_argument("--cn", action="store_true", help="use the Tencent 1.818.0 layout and sampled MD5")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    catalogs = ((".", "Update.info"), *CATALOGS[1:]) if args.cn else CATALOGS
    report = {}
    for package, index_name in catalogs:
        package_path = (root / package).resolve(strict=True)
        if not package_path.is_relative_to(root):
            raise ValueError(f"Package points outside {root}: {package}")
        report[index_name] = check_catalog(package_path, index_name, cn=args.cn)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(any(catalog["errors"] for catalog in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
