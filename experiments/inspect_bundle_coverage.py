#!/usr/bin/env python3
"""Check Unity bundle dependencies and Puffer paths against an APK and its indexes."""

import argparse
import json
from pathlib import Path
import zipfile

import UnityPy

from probe_resources import object_header
from verify_cdn_cache import CATALOGS, index_entries


def canonical(path):
    return (path.casefold().replace("\\", "/").removeprefix("assets/")
            .removeprefix("resdata/").removeprefix("sub_resdata/"))


def puffer_paths(tables, variant):
    reader, ids, metadata = object_header(tables, "PufferFilesSetting", variant)
    paths = []
    for row_id in ids:
        if reader.read_int() != row_id:
            raise ValueError(f"Puffer {variant} row ID mismatch")
        paths.append(canonical(reader.read_aligned_string()))
    if reader.Position != metadata["bytes"]:
        raise ValueError(f"Puffer {variant} has unparsed bytes")
    return set(paths) - {"pufupdate.info"}


def audit(apk_path, cdn):
    with zipfile.ZipFile(apk_path) as apk:
        manifest_archive = UnityPy.load(apk.read("assets/ResData/ResData"))
        tables = UnityPy.load(apk.read("assets/ResData/common/table.data"))
        embedded = {canonical(name) for name in apk.namelist()
                    if name.casefold().startswith(("assets/resdata/", "assets/map/"))}
    manifest = next(obj.read() for obj in manifest_archive.objects if obj.type.name == "AssetBundleManifest")
    names = {ident: canonical(path) for ident, path in manifest.AssetBundleNames}
    bundle_paths = set(names.values())
    edges = [(ident, dependency) for ident, entry in manifest.AssetBundleInfos
             for dependency in entry.AssetBundleDependencies]

    sources = {"APK": embedded}
    if cdn is not None:
        for package, index_name in CATALOGS:
            entries = index_entries((cdn / package / index_name).read_bytes())
            sources[index_name] = {canonical(path.as_posix()) for path, _ in entries}
    indexed = set.union(*sources.values())
    absent = bundle_paths - indexed

    puffer = {}
    for variant in ("JD", "HJ"):
        paths = puffer_paths(tables, variant)
        puffer[variant] = {"count": len(paths), "matching_bundles": len(paths & bundle_paths),
                           "sources": {source: len(paths & entries) for source, entries in sources.items()},
                           "missing_paths": sorted(paths - indexed)}

    return {
        "bundle_count": len(names),
        "covered_bundles": len(bundle_paths & indexed),
        "dependency_count": len(edges),
        "unknown_dependency_ids": sorted({ident for edge in edges for ident in edge if ident not in names}),
        "uncovered_dependency_targets": sorted({names[child] for _, child in edges if names.get(child) in absent}),
        "missing_bundle_paths": sorted(absent),
        "puffer": puffer,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path, help="original Android APK")
    parser.add_argument("--cdn", type=Path, help="profile directory containing the publisher indexes")
    args = parser.parse_args()
    print(json.dumps(audit(args.apk, args.cdn), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
