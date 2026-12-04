#!/usr/bin/env python3
"""Inventory Unity Mesh objects in the scene bundles of a local Global APK and cache."""

import argparse
import csv
import hashlib
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

import UnityPy

from inspect_bundle_coverage import canonical
from verify_cdn_cache import CATALOGS, index_entries


def index_cache(resources, additional_bundles=()):
    versions = defaultdict(list)
    for package, manifest in CATALOGS:
        root = resources / package
        for path, meta in index_entries((root / manifest).read_bytes()):
            key = canonical(path.as_posix())
            if key.startswith(('scene/single/', 'scene/block/')) or key in additional_bundles:
                versions[key].append((root.joinpath(*path.parts), meta))
    return versions


def index_scenes(archive, coverage):
    names = defaultdict(set)
    with coverage.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            names[row['root_bundle']].add(int(row['scene_class']))

    bundle = UnityPy.load(archive.read('assets/ResData/ResData'))
    manifest = next(obj.read() for obj in bundle.objects if obj.type.name == 'AssetBundleManifest')
    paths = {ident: canonical(path) for ident, path in manifest.AssetBundleNames}
    for ident, path in paths.items():
        if path.startswith(('scene/single/', 'scene/block/')):
            names.setdefault(path, set())
    for ident, info in manifest.AssetBundleInfos:
        classes = names.get(paths[ident], ())
        if not classes or not paths[ident].startswith('scene/single/'):
            continue
        for dependency in info.AssetBundleDependencies:
            path = paths[dependency]
            if path.startswith('scene/block/'):
                names[path].update(classes)
    return names


def mesh_names(payload):
    bundle = UnityPy.load(payload)
    objects = bundle.objects
    if not objects:
        raise ValueError('No Unity serialized objects could be read')
    return sorted((entry.assets_file.name, entry.path_id, entry.peek_name() or '')
                  for entry in objects if entry.type.name == 'Mesh')


def review_cases(path):
    cases = defaultdict(list)
    if path:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream, delimiter='\t'):
                key = (row['bundle'], row['serialized_file'], int(row['path_id']))
                if row['identity'] == 'mesh':
                    cases[key].append(row['case_id'])
    return cases


def inventory(apk, resources, coverage, out, cases):
    versions = index_cache(resources, {bundle for bundle, _, _ in cases})
    seen_cases = set()
    with ZipFile(apk) as archive, (out / 'map-mesh-inventory.tsv').open('w', encoding='utf-8', newline='') as meshes, \
            (out / 'map-mesh-bundles.tsv').open('w', encoding='utf-8', newline='') as bundles:
        embedded = {canonical(name): name for name in archive.namelist()
                    if name.casefold().startswith('assets/resdata/')}
        names = index_scenes(archive, coverage)
        for path in set(versions) | {bundle for bundle, _, _ in cases}:
            names.setdefault(path, set())
        mesh_rows = csv.writer(meshes, delimiter='\t', lineterminator='\n')
        bundle_rows = csv.writer(bundles, delimiter='\t', lineterminator='\n')
        mesh_rows.writerow(('bundle', 'serialized_file', 'path_id', 'mesh', 'case_ids'))
        bundle_rows.writerow(('bundle', 'scene_classes', 'source', 'md5', 'mesh_count', 'status'))
        for path, classes in sorted(names.items()):
            source, digest, entries = '', '', None
            files = versions.get(path, ())
            try:
                if files:
                    file, meta = files[0]
                    source = file.relative_to(resources).parts[0]
                    if any((m['size'], m['md5'].casefold()) != (meta['size'], meta['md5'].casefold())
                           for _, m in files):
                        raise ValueError('Conflicting CDN entries')
                    payload = file.read_bytes()
                    digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
                    if len(payload) != meta['size'] or digest != meta['md5'].casefold():
                        raise ValueError('CDN size or MD5 mismatch')
                elif path in embedded:
                    source = 'APK'
                    payload = archive.read(embedded[path])
                    digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
                else:
                    raise FileNotFoundError('Absent from the APK and cache indexes')
                entries = mesh_names(payload)
                status = 'inventoried'
            except FileNotFoundError:
                status = 'missing'
            except Exception as error:
                status = 'unreadable'
                print(f'{path}: {type(error).__name__}: {error}', flush=True)
            bundle_rows.writerow((path, ','.join(map(str, sorted(classes))), source, digest,
                                  len(entries) if entries is not None else '', status))
            for filename, path_id, mesh in entries or ():
                key = (path, filename, path_id)
                if key in cases:
                    seen_cases.add(key)
                mesh_rows.writerow((*key, mesh, ','.join(cases.get(key, ())) or '-'))
        if cases.keys() - seen_cases:
            raise ValueError(f'Unresolved mesh keys in the review cases: {sorted(cases.keys() - seen_cases)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apk', type=Path, required=True)
    parser.add_argument('--resources', type=Path, required=True)
    parser.add_argument('--coverage', type=Path, required=True, help='path to the SceneClass coverage TSV')
    parser.add_argument('--cases', type=Path, help='mesh review cases TSV')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    inventory(args.apk, args.resources, args.coverage, args.out, review_cases(args.cases))


if __name__ == '__main__':
    main()
