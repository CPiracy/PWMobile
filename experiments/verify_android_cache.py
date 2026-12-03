#!/usr/bin/env python3
"""Compare a stock Android cache inventory with the saved publisher indexes."""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from verify_cdn_cache import CATALOGS, index_entries


VERSION_FILES = ("ResVersion.txt", "SubResVersion.txt", "PufResVersion.txt")


def inventory(path, pattern, convert):
    entries = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        match = pattern.fullmatch(line)
        if match is None:
            raise ValueError(f"Invalid inventory row at {path}:{line_number}")
        value, raw_path = match.groups()
        name = PurePosixPath(raw_path)
        key = name.as_posix()
        if name.is_absolute() or not name.parts or ".." in name.parts or key in entries:
            raise ValueError(f"Invalid or duplicate inventory path at {path}:{line_number}")
        entries[key] = convert(value)
    return entries


def load_index(content):
    return {path.as_posix(): (record["size"], record["md5"].lower())
            for path, record in index_entries(content)}


def saved_file(controls, name, sizes):
    path = controls / name
    observed_size = sizes.get(f"VersionData/{name}")
    if observed_size is None:
        if path.exists():
            raise ValueError(f"{name} was exported but is absent from the Android inventory")
        return None
    data = path.read_bytes()
    if len(data) != observed_size:
        raise ValueError(f"{name} differs in size from the Android inventory")
    return data


def compare_group(catalog, local_index, version, prefix, sizes, digests):
    remote = load_index(catalog)
    saved = load_index(local_index) if local_index is not None else {}
    verified = {key for key, (size, digest) in remote.items()
                if sizes.get(prefix + key) == size and digests.get(prefix + key) == digest}
    present = {key for key in remote if prefix + key in sizes}
    changed = {key for key, info in saved.items() if key in remote and remote[key] != info}
    return {
        "publisher_index_sha256": hashlib.sha256(catalog).hexdigest(),
        "publisher_index_files": len(remote),
        "publisher_index_bytes": sum(size for size, _ in remote.values()),
        "device_version": version.decode("utf-8-sig").strip() if version is not None else None,
        "device_index_sha256": hashlib.sha256(local_index).hexdigest() if local_index is not None else None,
        "device_index_files": len(saved),
        "device_index_verified": len(saved.keys() & verified - changed),
        "index_records_changed": sorted(changed),
        "device_index_keys_without_publisher_record": sorted(saved.keys() - remote.keys()),
        "cache_files_verified": len(verified),
        "cache_bytes_verified": sum(remote[key][0] for key in verified),
        "cache_files_missing": len(remote.keys() - present),
        "cache_present_but_unverified": sorted(present - verified),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mirror", type=Path, help="directory containing the three saved CDN packages")
    parser.add_argument("--stat", required=True, type=Path, help="Android stat output with relative paths")
    parser.add_argument("--md5", required=True, type=Path, help="Android md5sum output with relative paths")
    parser.add_argument("--indexes", required=True, type=Path, help="exported Android VersionData directory")
    args = parser.parse_args()
    sizes = inventory(args.stat, re.compile(r"([0-9]+) (.+)"), int)
    digests = inventory(args.md5, re.compile(r"([0-9a-fA-F]{32}) [ *](.+)"), str.lower)
    report = {}
    for (group, index_name), version_name in zip(CATALOGS, VERSION_FILES, strict=True):
        prefix = "" if group == "UpdateResPackage" else group + "/"
        catalog = (args.mirror / group / index_name).read_bytes()
        local_index = saved_file(args.indexes, index_name, sizes)
        version = saved_file(args.indexes, version_name, sizes)
        report[group] = compare_group(catalog, local_index, version, prefix, sizes, digests)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
