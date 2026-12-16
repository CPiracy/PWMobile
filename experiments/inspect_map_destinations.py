#!/usr/bin/env python3
"""Audit the coordinates published by the local Global 17990 JD client."""

import argparse
from array import array
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import runpy
import struct
import sys
from zipfile import ZipFile


TABLES = ('SceneClass', 'TeleportFeiTian', 'TeleportInScene', 'Teleport', 'SceneEvent')
COMPONENTS = {'TeleportFeiTian', 'TeleportInScene', 'TeleportPoint'}
REGION_CELL = struct.Struct('<Ihhh')
INTERVAL = struct.Struct('<HH')
FLOAT32 = struct.Struct('<f')
sys.dont_write_bytecode = True


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def float32(number):
    return FLOAT32.unpack(FLOAT32.pack(number))[0]


def table_xyz(row, field):
    return tuple(row['m_' + field + axis] for axis in 'XYZ')


def prefab_evidence(apk, unity):
    evidence = {}
    for member in ('assets/ResData/model/teleport.data', 'assets/ResData/model/teleportfeitian.data'):
        body = apk.read(member)
        env = unity.load(body)
        objects = []
        for obj in env.objects:
            if obj.type.name == 'MonoBehaviour':
                component = obj.read(check_read=False)
                if component.m_Script:
                    name = component.m_Script.read().m_ClassName
                    if name in COMPONENTS:
                        objects.append({'type': name, 'path_id': obj.path_id, 'bytes': obj.byte_size})
        evidence[member] = {'sha256': sha256(body), 'components': objects, 'container_keys': sorted(env.container)}
    return evidence


def read_catalogs(profile, audit):
    checks, files, related = {}, defaultdict(list), []
    for kind, package in audit['PACKAGES'].items():
        root = profile / package
        data = (root / (kind + '.info')).read_bytes()
        checks[kind] = sha256(data)
        for raw, attrs in json.loads(data).items():
            name = audit['canonical'](raw)
            relative = PurePosixPath(raw.replace('\\', '/'))
            if name.startswith('map/') and name.endswith('.poles'):
                assert not relative.is_absolute() and '..' not in relative.parts and ':' not in raw
                files[name].append((root / relative, attrs))
            if any(table.lower() in relative.name.lower() for table in TABLES):
                related.append((kind, name, root / relative, attrs))
    return checks, dict(files), related


def entry_overlays(related, scenes):
    comparisons = {}
    for kind, name, path, attrs in related:
        if not name.endswith('/sceneclass_jd.txt'):
            continue
        body = path.read_bytes()
        digest = hashlib.md5(body, usedforsecurity=False).hexdigest()
        assert len(body) == attrs['size'] and digest == attrs['md5'].casefold(), path
        records = {int(row['Id']): tuple(float32(float(row['Entry_' + axis])) for axis in 'xyz')
                   for row in csv.DictReader(body.decode('utf-8-sig').splitlines(), delimiter='\t',
                                             quoting=csv.QUOTE_NONE)
                   if row['Id'].lstrip('-').isdigit()}
        comparisons[f'{kind}/{name}'] = {
            'sha256': sha256(body), 'rows': len(records), 'apk_only': sorted(scenes.keys() - records.keys()),
            'overlay_only': sorted(records.keys() - scenes.keys()),
            'entry_xyz_differences': [key for key, xyz in sorted(records.items())
                                      if key in scenes and table_xyz(scenes[key], 'Entry') != xyz],
        }
    return comparisons


def load_grid(profile, nav, catalog, poles):
    source = profile / nav['local_source']
    body = source.read_bytes()
    digest = sha256(body)
    assert digest == nav['file_sha256'], source
    indexed = [attrs for path, attrs in catalog[nav['path']] if path == source]
    md5 = hashlib.md5(body, usedforsecurity=False).hexdigest()
    assert indexed and all(item['size'] == len(body) and item['md5'].casefold() == md5 for item in indexed)

    offsets = array('Q')
    info = poles.read_poles(body, cell_offsets=offsets)
    final = offsets[-1]
    main, extra = poles.CELL.unpack_from(body, final)
    region_start = final + poles.CELL.size + INTERVAL.size * (main + extra)
    return body, offsets, info, region_start


def cell_key(row, info):
    x, _, z = row['xyz']
    width, depth = info['world_size']
    nx, nz = info['grid']
    if not (math.isfinite(x) and math.isfinite(z) and 0 <= x < width and 0 <= z < depth):
        return None
    ix, iz = int(x / info['step']), int(z / info['step'])
    return (ix, iz) if ix < nx and iz < nz else None


def region_cells(body, offset, keys, region_header):
    hits = defaultdict(dict)
    wanted = {(2 * x + 1, 2 * z + 1): (x, z) for x, z in keys if x <= 16383 and z <= 16383}
    while offset < len(body):
        region_id, cells = region_header.unpack_from(body, offset)
        offset += region_header.size
        for _ in range(cells):
            length, x, z, count = REGION_CELL.unpack_from(body, offset)
            assert count >= 0 and length == REGION_CELL.size + INTERVAL.size * count
            offset += REGION_CELL.size
            if count and (cell := wanted.get((x, z))) is not None:
                values = [INTERVAL.unpack_from(body, offset + i * INTERVAL.size)[0] for i in range(count)]
                hits[cell].setdefault(region_id, []).extend(values)
            offset += INTERVAL.size * count
    assert offset == len(body)
    return hits


def heights_text(centimeters):
    return '|'.join(f'{top / 100:.2f}' for top in sorted(set(centimeters)))


def classify_y(row, base, extra, regions, step):
    y = row['xyz'][1]
    tops = sorted(set(base))
    within_step = [top for top in tops if abs(y - top / 100) <= step]
    at_cm = [top for top in tops if round(y * 100) == top]
    distances = {top: float32(abs(y - float32(top / 100))) for top in tops}
    close_base = min(distances.values(), default=None)
    y_state = (
        'no_base_surface' if not tops else 'matches_base_centimeter' if at_cm else
        'multiple_surfaces_within_step' if len(within_step) > 1 else 'one_surface_within_step' if within_step else
        'below_all_base_surfaces' if y < tops[0] / 100 else 'above_all_base_surfaces' if y > tops[-1] / 100 else
        'between_surfaces_with_no_match'
    )
    row.update(
        base_interval_count=len(base), base_y=heights_text(base), exact_cm_y=heights_text(at_cm),
        exact_float32_y=heights_text(top for top in tops if distances[top] == 0),
        base_y_within_step=heights_text(within_step), y_result=y_state,
        closest_base_y=heights_text(top for top in tops if distances[top] == close_base),
        grid_extra_interval_count=len(extra), grid_extra_y=heights_text(extra),
        region_y=';'.join(f'{rid}:{heights_text(values)}' for rid, values in sorted(regions.items())),
        cell_result='base_empty' if not tops else 'one_base_surface' if len(tops) == 1 else 'multiple_base_surfaces',
    )


def audit_grid(rows, source, catalog, profile, poles):
    body, offsets, info, region_start = load_grid(profile, source, catalog, poles)
    keys = [cell_key(row, info) for row in rows]
    regions = region_cells(body, region_start, {key for key in keys if key is not None}, poles.REGION)
    for row, key in zip(rows, keys):
        row['grid_step'] = info['step']
        if key is None:
            row['cell_result'] = 'outside_grid'
            continue
        x, z = key
        offset = offsets[x * info['grid'][1] + z]
        main, extra = poles.CELL.unpack_from(body, offset)
        begin = offset + poles.CELL.size
        tops = [INTERVAL.unpack_from(body, begin + i * INTERVAL.size)[0] for i in range(main + extra)]
        row.update(cell_x=x, cell_z=z)
        classify_y(row, tops[:main], tops[main:], regions.get(key, {}), info['step'])
    return {'region_count': info['regions'], 'region_cell_count': info['region_cells']}


def point(kind, ident, coord_role, xyz_scene=None, xyz=None, target_class=None):
    return dict(source=kind, id=ident, coord_role=coord_role, xyz_scene_class=xyz_scene,
                target_scene_class=target_class, xyz=xyz)


def points(tables):
    entries = [point('SceneClass.Entry', key, 'scene_entry_reference', key, table_xyz(row, 'Entry'), key)
               for key, row in sorted(tables['SceneClass'].items())]
    markers = [point('TeleportFeiTian', key, 'departure_portal_marker', key, table_xyz(row, 'TelePos'))
               for key, row in sorted(tables['TeleportFeiTian'].items())]
    intra = [point('TeleportInScene', key, 'destination_xyz_unavailable')
             for key in sorted(tables['TeleportInScene'])]
    regular = [point('Teleport', key, 'origin_only', row['m_SrcSceneID'], table_xyz(row, 'SrcPos'), row['m_DstSceneID'])
               for key, row in sorted(tables['Teleport'].items())]
    assert not tables['SceneEvent'], 'Verify the coordinate semantics of the SceneEvent rows.'
    return entries + markers + intra + regular


def write_csv(rows, path):
    headers = ('source', 'id', 'coord_role', 'xyz_scene_class', 'target_scene_class', 'target_class_exists',
               'x', 'y', 'z', 'mode', 'poles', 'poles_rule', 'cell_result', 'grid_step', 'cell_x', 'cell_z',
               'base_interval_count', 'base_y', 'y_result', 'exact_cm_y', 'exact_float32_y',
               'base_y_within_step', 'closest_base_y',
               'grid_extra_interval_count', 'grid_extra_y', 'region_y')
    with path.open('w', encoding='utf-8', newline='') as stream:
        out = csv.DictWriter(stream, headers, lineterminator='\n')
        out.writeheader()
        for row in rows:
            coords = {axis: format(value, '.9g') for axis, value in zip('xyz', row['xyz'] or ())}
            values = row | coords
            out.writerow({key: values.get(key) for key in headers})


def summarize_rows(rows):
    return {
        'records': len(rows), 'known_xyz': sum(row['xyz'] is not None for row in rows),
        'known_target_class': sum(row['target_scene_class'] is not None for row in rows),
        'cells': dict(sorted(Counter(row['cell_result'] for row in rows).items())),
        'height_checks': dict(sorted(Counter(row['y_result'] for row in rows if 'y_result' in row).items())),
        'multiple_base_surfaces_with_exact_cm_match': sum(
            row['cell_result'] == 'multiple_base_surfaces' and bool(row.get('exact_cm_y')) for row in rows),
        'multiple_base_surfaces_with_exact_float32_match_and_no_extra_data': sum(
            row['cell_result'] == 'multiple_base_surfaces' and bool(row.get('exact_float32_y'))
            and not row['grid_extra_interval_count'] and not row['region_y'] for row in rows),
        'base_layer_unambiguous_within_one_step_and_no_extra_data': sum(
            row['cell_result'] == 'one_base_surface' and bool(row['base_y_within_step'])
            and not row['grid_extra_interval_count'] and not row['region_y'] for row in rows),
        'grid_extra_hits': sum(bool(row.get('grid_extra_interval_count')) for row in rows),
        'region_hits': sum(bool(row.get('region_y')) for row in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apk', type=Path, required=True, help='Original Global 17990 APK')
    parser.add_argument('--dump', type=Path, required=True, help='Metadata and dump.cs from the same APK')
    parser.add_argument('--profile', type=Path, required=True, help='Local directory containing the three ASTC packages')
    parser.add_argument('--scene-inventory', type=Path, required=True, help='Verified scene-classes.jsonl input')
    parser.add_argument('--out', type=Path, required=True, help='Directory for destinations.csv and summary.json')
    parser.add_argument('--experiments', type=Path, default=Path(__file__).resolve().parent,
                        help='Directory containing the other PWMobile experiments')
    parser.add_argument('--unitypy-path', type=Path, help='Optional import directory for UnityPy')
    args = parser.parse_args()

    if args.unitypy_path is not None:
        sys.path.insert(0, str(args.unitypy_path))
    sys.path.insert(0, str(args.experiments))
    from inspect_ifix_metadata import PATCH_PATH, inspect as inspect_ifix
    from pwm.game import navigation as poles
    import UnityPy

    audit = runpy.run_path(str(args.experiments / 'inspect_dungeon_catalog.py'))
    schema = (args.dump / 'out/dump.cs').read_text(encoding='utf-8-sig')
    with ZipFile(args.apk) as apk:
        metadata = apk.read('assets/bin/Data/Managed/Metadata/global-metadata.dat')
        assert sha256(metadata) == sha256((args.dump / 'global-metadata.dat').read_bytes())
        table_body = apk.read('assets/ResData/common/table.data')
        archive = UnityPy.load(table_body)
        decoded = {name: audit['read_table'](archive, schema, name, 'JD') for name in TABLES}
        prefab = prefab_evidence(apk, UnityPy)

    with args.scene_inventory.open(encoding='utf-8') as stream:
        scene_index = {row['scene_id']: row for row in map(json.loads, stream)}
    tables = {name: decoded[name][0] for name in TABLES}
    assert scene_index.keys() == tables['SceneClass'].keys()
    catalog_checks, catalog, overlays = read_catalogs(args.profile, audit)
    locale_comparisons = entry_overlays(overlays, tables['SceneClass'])
    update = args.profile / audit['PACKAGES']['Update']
    patch_report = inspect_ifix((update / PATCH_PATH).read_bytes())
    patch_index = json.loads((update / 'Update.info').read_bytes())[PATCH_PATH]
    assert patch_report['bytes'] == patch_index['size'] and patch_report['md5'] == patch_index['md5'].upper()
    rows = points(tables)
    grids = defaultdict(list)
    for row in rows:
        if row['target_scene_class'] is not None:
            row['target_class_exists'] = row['target_scene_class'] in scene_index
        class_id = row['xyz_scene_class']
        if row['xyz'] is None:
            row['cell_result'] = 'no_published_xyz'
            continue
        if class_id not in scene_index:
            row['cell_result'] = 'xyz_scene_class_missing'
            continue
        scene = scene_index[class_id]
        nav = scene['navigation']
        row.update(mode=scene['mode'], poles=nav['path'], poles_rule=nav['source_rule'])
        if nav['path'] is None:
            row['cell_result'] = 'no_resolved_poles'
        else:
            grids[nav['path']].append(row)

    layouts = [audit_grid(group, scene_index[group[0]['xyz_scene_class']]['navigation'], catalog, args.profile, poles)
               for group in grids.values()]

    counts = {name: summarize_rows([row for row in rows if row['source'] == name])
              for name in ('SceneClass.Entry', 'TeleportFeiTian', 'TeleportInScene', 'Teleport')}
    controls = [row for row in rows if row['id'] in {3, 5, 11, 12, 36, 93, 487, 1333}]
    summary = {
        'build': 'Global AppGallery 1.799.0 (17990), JD, ASTC 3715', 'metadata_sha256': sha256(metadata),
        'table_bundle_sha256': sha256(table_body), 'tables': {name: decoded[name][1] for name in TABLES},
        'catalog_sha256': catalog_checks, 'related_catalog_paths': sorted({(kind, name) for kind, name, *_ in overlays}),
        'entry_overlays_compared': locale_comparisons, 'prefab_evidence': prefab,
        'ifix': {key: patch_report[key] for key in ('sha256', 'md5', 'bindings')},
        'distinct_poles_verified': len(grids),
        'poles_with_regions': sum(layout['region_count'] > 0 for layout in layouts),
        'total_poles_region_cells': sum(layout['region_cell_count'] for layout in layouts),
        'records_by_source': counts, 'controls': controls,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(rows, args.out / 'destinations.csv')
    (args.out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'distinct_poles_verified': len(grids), 'records_by_source': counts}, ensure_ascii=False))


if __name__ == '__main__':
    main()
