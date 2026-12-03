#!/usr/bin/env python3
"""Verify the sampled SceneResource 23 bundles before reading Unity objects."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile

import UnityPy


SCENES = ("scene/single/cj_3jie_yy_single.data", "scene/block/cj_3jie_yy_block.data")


def inspect(path, index):
    matches = [meta for name, meta in index.items() if PurePosixPath(name).name == path.name]
    if len(matches) != 1:
        raise ValueError(f"{path.name}: expected one entry in SubUpdate.info")
    expected = matches[0]
    contents = path.read_bytes()
    md5 = hashlib.md5(contents, usedforsecurity=False).hexdigest()
    if len(contents) != expected["size"] or md5.lower() != expected["md5"].lower():
        raise ValueError(f"{path.name}: size or checksum differs from SubUpdate.info")

    archive = UnityPy.load(contents)
    objects = list(archive.objects)
    counts = Counter(obj.type.name for obj in objects)
    streamed = [
        bool(obj.read().m_IsStreamedSceneAssetBundle)
        for obj in objects if obj.type.name == "AssetBundle"
    ]
    navigation = [
        [ref.m_FileID, ref.m_PathID]
        for obj in objects if obj.type.name == "NavMeshSettings"
        if (ref := getattr(obj.read(), "m_NavMeshData", None)) is not None
    ]
    return {
        "file": path.name,
        "size": len(contents),
        "sha256": hashlib.sha256(contents).hexdigest(),
        "streamed_scene": any(streamed),
        "objects": dict(sorted(counts.items())),
        "navmesh_references": navigation,
    }


def dependency_closure(apk_path, index, samples):
    with zipfile.ZipFile(apk_path) as apk:
        manifest_bundle = UnityPy.load(apk.read("assets/ResData/ResData"))
        apk_sizes = {item.filename.lower(): item.file_size for item in apk.infolist()}
    manifest = next(obj.read() for obj in manifest_bundle.objects if obj.type.name == "AssetBundleManifest")
    paths = {ident: path.lower() for ident, path in manifest.AssetBundleNames}
    ids = {path: ident for ident, path in paths.items()}
    infos = dict(manifest.AssetBundleInfos)
    pending = [ids[path] for path in SCENES]
    visited = set()
    while pending:
        ident = pending.pop()
        if ident not in visited:
            visited.add(ident)
            pending.extend(infos[ident].AssetBundleDependencies)

    optional_sizes = {key.lower().removeprefix("resdata/sub_resdata/"): meta["size"]
                      for key, meta in index.items()}
    sample_sizes = {entry["file"].lower(): entry["size"] for entry in samples}
    result = []
    for path in sorted(paths[ident] for ident in visited):
        apk_entry = "assets/resdata/" + path
        sample_name = PurePosixPath(path).name
        if apk_entry in apk_sizes:
            status, size = "apk", apk_sizes[apk_entry]
        elif sample_name in sample_sizes:
            status, size = "sample", sample_sizes[sample_name]
        else:
            status, size = "missing", optional_sizes.get(path)
        result.append({"path": path, "status": status, "size": size})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path, help="official SubUpdate.info")
    parser.add_argument("samples", type=Path, help="directory with downloaded .data samples")
    parser.add_argument("apk", type=Path, help="original Global APK")
    args = parser.parse_args()
    index = json.loads(args.index.read_text(encoding="utf-8-sig"))
    files = sorted(args.samples.glob("*.data"))
    if not files:
        raise ValueError("No bundle samples in the selected directory")
    samples = [inspect(path, index) for path in files]
    print(json.dumps({"samples": samples,
                      "dependencies": dependency_closure(args.apk, index, samples)}, indent=2))


if __name__ == "__main__":
    main()
