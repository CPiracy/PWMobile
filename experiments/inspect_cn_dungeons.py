#!/usr/bin/env python3
"""Audit dungeon resource references in the original CN 1.818.0 APK."""

import argparse
import csv
import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import UnityPy

from probe_resources import object_header, schema_fields


TABLE_MEMBER = 'assets/ResData/common/table.data'
MANIFEST_MEMBER = 'assets/ResData/ResData'
TABLES = (
    'CopyScene', 'CopySceneRule', 'CopySceneBonus', 'CopySceneOpen', 'CopySceneEnterCount',
    'CopySceneOpenCheck', 'CopySceneRandomInfo', 'CopySceneXiuZhenTurnInfo',
    'CopysceneDifficultySelect', 'SceneClass', 'SceneResource', 'SceneRule',
    'SceneBlockArea', 'SceneBlockInfo', 'PufferFilesSetting', 'SceneNpc', 'SceneMonster',
    'SceneEvent', 'ScenePath', 'XiuZhenLevel',
)


def load_layouts(reference):
    schema = reference.read_text(encoding="utf-8-sig")
    layouts = {table: schema_fields(schema, table) for table in TABLES}
    layouts["SceneResource"].insert(5, ("int", "m_SpecialAudioUnderWater"))
    layouts["SceneRule"].append(("int", "m_ChildViewCount"))
    return layouts


def read_rows(reader, keys, fields, limit, alignment):
    primitives = {
        'int': reader.read_int, 'sbyte': reader.read_byte,
        'float': reader.read_float, 'string': reader.read_aligned_string,
    }
    id_field = next(field for _, field in fields if field in ('m_Id', 'm_SceneID'))
    rows = {}
    for key in keys:
        row = {}
        for kind, field in fields:
            if alignment == 'before_non_sbyte' and kind != 'sbyte':
                reader.align_stream()
            if kind.endswith('[]'):
                count = reader.read_int()
                assert 0 <= count <= (limit - reader.Position) // 4, (key, field, count)
                read = primitives[kind[:-2]]
                row[field] = [read() for _ in range(count)]
            else:
                row[field] = primitives[kind]()
                if kind == 'sbyte' and alignment == 'per_sbyte':
                    reader.align_stream()
            if field == id_field:
                assert row[field] == key, (field, key, row[field])
        rows[key] = row
    assert reader.Position == limit and len(rows) == len(keys), (reader.Position, limit)
    return rows


def decode_edition(bundle, layouts, edition):
    tables, evidence = {}, {}
    for table, fields in layouts.items():
        reader, ids, metadata = object_header(bundle, table, edition)
        start = reader.Position
        modes = ("per_sbyte", "before_non_sbyte", "none") if any(
            kind == "sbyte" for kind, _ in fields
        ) else ("none",)
        for alignment in modes:
            reader.Position = start
            try:
                tables[table] = read_rows(reader, ids, fields, metadata["bytes"], alignment)
            except (AssertionError, ValueError, IndexError):
                continue
            evidence[table] = {**metadata, "member": metadata["path"], "alignment": alignment,
                               "row_offset": start, "ids_and_end_verified": True}
            break
        else:
            raise ValueError(f"{table} {edition} does not match the observed CN layout")
    return tables, evidence


def canonical(path):
    value = path.replace('\\', '/').strip('/').casefold()
    return value.removeprefix('assets/').removeprefix('resdata/').removeprefix('sub_resdata/')


def asset_indexes(apk):
    members = {canonical(n) for n in apk.namelist() if n.casefold().startswith(('assets/resdata/', 'assets/map/'))}
    env = UnityPy.load(apk.read(MANIFEST_MEMBER))
    obj = next(obj for obj in env.objects if obj.type.name == 'AssetBundleManifest')
    manifest = obj.read_typetree()
    names = {i: canonical(n) for i, n in manifest['AssetBundleNames']}
    info = dict(manifest['AssetBundleInfos'])
    assert len(names) == len(set(names.values())) == len(manifest['AssetBundleNames'])
    assert names.keys() == info.keys()
    dependencies = {names[i]: tuple(names[item] for item in row['AssetBundleDependencies']) for i, row in info.items()}
    env = UnityPy.load(apk.read('assets/bin/Data/globalgamemanagers'))
    obj = next(obj for obj in env.objects if obj.type.name == 'BuildSettings')
    scenes = {Path(p).stem.casefold() for p in obj.read_typetree()['scenes']}
    return members, dependencies, scenes


def as_scene_bundle(name, default_dir):
    name = canonical(name).removesuffix('.unity').removesuffix('.data')
    if not name or not re.fullmatch(r'[a-z0-9_/]+', name):
        return ''
    if name.startswith('scene/'):
        return name + '.data'
    base = name.rsplit('/', maxsplit=1)[-1]
    section = 'single' if base.endswith('_single') else default_dir
    return f'scene/{section}/{base}.data'


def as_poles(name):
    name = canonical(name)
    if not name or name in ('0', '-1') or not re.fullmatch(r'[a-z0-9_/. -]+', name):
        return ''
    return 'map/' + name.removeprefix('map/').removesuffix('.poles') + '.poles'


def add_reference(references, path, source):
    if path:
        references[path].add(source)


def block_slot(row, id_, block_infos):
    info = block_infos.get(row['m_BlockID'])
    if info is None or id_ not in info['m_SceneClassId']:
        return None
    i = info['m_SceneClassId'].index(id_)
    fields = ('m_LengthX', 'm_LengthZ', 'm_OffsetX', 'm_OffsetZ', 'm_ScenePolesInfo')
    assert all(len(info[f]) == len(info['m_SceneClassId']) for f in fields), id_
    return {f.removeprefix('m_'): info[f][i] for f in fields}


def expand_scene_references(scene_id, row, data, areas_by_resource, assets):
    present, dependencies, built_in, puffer = assets
    resource_id = row['m_SceneResource']
    resource = data['SceneResource'][resource_id]
    name = resource['m_ResName']
    normalized_name = canonical(name).removesuffix('.unity').removesuffix('.data')
    is_built_in = normalized_name in built_in
    geometry = defaultdict(set)
    nav = defaultdict(set)

    if not is_built_in:
        root = as_scene_bundle(name, 'block')
        base = root.removesuffix('.data') + '_base.data'
        found = [p for p in (root, base) if p in dependencies or p in puffer or p in present]
        for path in found or [root]:
            add_reference(geometry, path, 'SceneResource.ResName')

    selected_areas = []
    for area in areas_by_resource[resource_id]:
        if area['m_SceneClassId'] not in (-1, scene_id):
            continue
        selected_areas.append(area['m_Id'])
        add_reference(geometry, as_scene_bundle(area['m_BlockName'], 'block'), 'SceneBlockArea.BlockName')
        for name in set(area['m_Scene']):
            add_reference(geometry, as_scene_bundle(name, 'block'), 'SceneBlockArea.Scene')

    primary = tuple(geometry)
    for path in primary:
        if not path.startswith('scene/block/') or path.endswith('_low.data'):
            continue
        low = path.removesuffix('.data') + '_low.data'
        if low in dependencies or low in puffer or low in present or path not in dependencies:
            add_reference(geometry, low, 'low variant of SceneBlock reference')

    pending = list(geometry)
    while pending:
        ref = pending.pop()
        for dep in dependencies.get(ref, ()):
            if dep not in geometry:
                pending.append(dep)
            add_reference(geometry, dep, 'Unity dependency')

    slot = block_slot(row, scene_id, data['SceneBlockInfo'])
    add_reference(nav, as_poles(resource['m_ScenePolesInfo']), 'SceneResource.ScenePolesInfo')
    if slot is not None:
        add_reference(nav, as_poles(slot['ScenePolesInfo']), 'SceneBlockInfo.ScenePolesInfo')
    return geometry, nav, selected_areas, slot, is_built_in


def status(path, indexes):
    apk, unity, _, puffer = indexes
    if path in apk:
        return 'in_apk'
    if path in puffer:
        return 'in_puffer'
    if path in unity:
        return 'unity_only'
    return 'unindexed'


def count_status(paths, indexes):
    counts = Counter(status(p, indexes) for p in paths)
    return {label: counts[label] for label in ('in_apk', 'in_puffer', 'unity_only', 'unindexed')}


def rule_cells(prefix, row):
    return {prefix + k.removeprefix('m_'): row.get(k, '') for k in (
        'm_Id', 'm_MinLv', 'm_BonusID', 'm_MapShowLineLable',
        'm_ClientCountDownSinceLeftTime', 'm_MythActivityId', 'm_MythSeasonStageGroupID',
    )}


def copy_groups(data):
    by_copy = defaultdict(list)
    for i, scene in data['SceneClass'].items():
        copy_id = scene['m_CopySceneID']
        if copy_id > 0:
            by_copy[copy_id].append(i)
    return by_copy


def all_asset_rows(edition, geom_sources, nav_sources, indexes):
    _, unity, _, puffer = indexes
    by_file = []
    for kind, sources in (('geometry_or_dependency', geom_sources), ('navigation', nav_sources)):
        for path, refs in sorted(sources.items()):
            puffer_id, puffer_path = puffer.get(path, ('', ''))
            by_file.append({
                'edition': edition, 'kind': kind, 'path': path, 'availability': status(path, indexes),
                'PufferId': puffer_id, 'PufferFilePath': puffer_path, 'UnityManifest': int(path in unity),
                'CopySceneIds': '|'.join(str(i) for i in sorted(refs['copies'])),
                'SceneClassIds': '|'.join(str(i) for i in sorted(refs['classes'])),
                'reference_fields': '|'.join(sorted(refs['sources'])),
            })
    return by_file


def record_sources(assets, seen, copy_id, scene_id):
    for name, sources in assets.items():
        seen[name]['copies'].add(copy_id)
        seen[name]['classes'].add(scene_id)
        seen[name]['sources'].update(sources)


def join_edition(edition, data, indexes):
    scenes = data['SceneClass']
    copies = data['CopyScene']
    resources = data['SceneResource']
    _, manifest, built_in, puffer = indexes
    rules = data['CopySceneRule']
    by_copy = copy_groups(data)
    missing_copy = {copy_id: rows for copy_id, rows in by_copy.items() if copy_id not in copies}
    areas = defaultdict(list)
    for a in data['SceneBlockArea'].values():
        assert len(a['m_Class']) == len(a['m_Scene']), a['m_Id']
        areas[a['m_SceneResourceId']].append(a)
    npcs = Counter(row['m_SceneID'] for row in data['SceneNpc'].values())
    paths = Counter(row['m_SceneResID'] for row in data['ScenePath'].values())
    cultivation = defaultdict(list)
    for i, row in data['XiuZhenLevel'].items():
        if row['m_PassXiuZhenCopySceneId'] > 0:
            cultivation[row['m_PassXiuZhenCopySceneId']].append(i)
    details = []
    catalog = []
    geom_sources = defaultdict(lambda: defaultdict(set))
    nav_sources = defaultdict(lambda: defaultdict(set))
    for copy_id, copy_row in sorted(copies.items()):
        class_ids = sorted(by_copy[copy_id])
        geoms = set()
        nav_paths = set()
        source_ids = set()
        class_rows = []
        for scene_id in class_ids:
            scene = scenes[scene_id]
            res_id = scene['m_SceneResource']
            source = scene['m_SourceSceneClass']
            geom, nav, area_ids, slot, is_built_in = expand_scene_references(scene_id, scene, data, areas, indexes)
            source_slot = block_slot(scenes[source], source, data['SceneBlockInfo']) if source > 0 and source in scenes else None
            geoms.update(geom)
            nav_paths.update(nav)
            if source > 0:
                source_ids.add(source)
            record_sources(geom, geom_sources, copy_id, scene_id)
            record_sources(nav, nav_sources, copy_id, scene_id)
            scene_rule = data['SceneRule'].get(scene['m_SceneRuleID'], {})
            class_rows.append({
                'edition': edition, 'CopySceneID': copy_id, 'SceneClassID': scene_id,
                'SceneResource': res_id, 'ResName': resources[res_id]['m_ResName'],
                'SceneRuleID': scene['m_SceneRuleID'], 'SceneRuleFound': int(bool(scene_rule)),
                'Type': scene['m_Type'], 'OriginalWorldLoad': scene['m_IsOriginalWorldLoad'],
                'BigWorldLoad': scene['m_IsBigWorldLoad'], 'BattleWorldLoad': scene['m_IsBattleWorldLoad'],
                'BlockID': scene['m_BlockID'], 'SceneBlockAreaIDs': '|'.join(map(str, sorted(area_ids))),
                'HasBlockInfoSlot': int(slot is not None), 'EmbeddedUnityScene': int(is_built_in),
                'SourceSceneClass': source, 'SourceSceneClassFound': int(source > 0 and source in scenes),
                'SceneNpcCount': npcs[scene_id], 'SourceSceneNpcCount': npcs[source] if source > 0 else 0,
                'SceneResourcePathCount': paths[res_id],
                'ScenePolesInfo': resources[res_id]['m_ScenePolesInfo'],
                'BlockPolesInfo': slot['ScenePolesInfo'] if slot else '',
                'SourceClassBlockPolesInfo': source_slot['ScenePolesInfo'] if source_slot else '',
                'BlockLengthX': slot['LengthX'] if slot else '', 'BlockLengthZ': slot['LengthZ'] if slot else '',
                'BlockOffsetX': slot['OffsetX'] if slot else '', 'BlockOffsetZ': slot['OffsetZ'] if slot else '',
                'GeometryAndDependencyCount': len(geom), 'NavigationCount': len(nav),
            })
        details.extend(class_rows)
        rule = rules.get(copy_row['m_RuleID'], {})
        open_row = data['CopySceneOpen'].get(copy_row['m_OpenID'], {})
        resource_ids = {scenes[i]['m_SceneResource'] for i in class_ids}
        scene_counts = {'scene_' + k: v for k, v in count_status((p for p in geoms if p.startswith('scene/')), indexes).items()}
        geo_counts = {'geometry_' + k: v for k, v in count_status(geoms, indexes).items()}
        nav_counts = {'navigation_' + k: v for k, v in count_status(nav_paths, indexes).items()}
        catalog.append({
            'edition': edition, 'CopySceneID': copy_id,
            **{k.removeprefix('m_'): v for k, v in copy_row.items() if k != 'm_Id'},
            **rule_cells('Rule_', rule),
            'OpensBeginDate': open_row.get('m_BeginDate', ''), 'OpensEndDate': open_row.get('m_EndDate', ''),
            'SceneClassCount': len(class_ids), 'SceneClassIDs': '|'.join(map(str, class_ids)),
            'SceneResourceIDs': '|'.join(map(str, sorted(resource_ids))),
            'SourceSceneClassIDs': '|'.join(map(str, sorted(source_ids))),
            'XiuZhenPassRequirementIDs': '|'.join(map(str, cultivation[copy_id])),
            'NPCPlacementRowsDirect': sum(npcs[i] for i in class_ids),
            'NPCPlacementRowsSource': sum(npcs[i] for i in source_ids),
            'DistinctSceneResourcePathRows': sum(paths[i] for i in resource_ids),
            **scene_counts, **geo_counts, **nav_counts,
        })
    scene_paths = {name for name in geom_sources if name.startswith('scene/')}
    unity_scene_paths = {name for name in manifest if name.startswith('scene/')}
    remaining = set(manifest) - indexes[0]
    source_class_ids = {d['SourceSceneClass'] for d in details if d['SourceSceneClass'] > 0}
    all_nav_paths = {as_poles(r['m_ScenePolesInfo']) for r in resources.values()}
    all_nav_paths.update(as_poles(name) for r in data['SceneBlockInfo'].values() for name in r['m_ScenePolesInfo'])
    all_nav_paths.discard('')
    asset_rows = all_asset_rows(edition, geom_sources, nav_sources, indexes)
    summary = {
        'CopyScene_catalog': len(copies), 'SceneClass_positive_CopySceneID': sum(map(len, by_copy.values())),
        'SceneClasses_joined': len(details), 'SceneClasses_dangling_copy': missing_copy,
        'CopyScene_without_SceneClass': [row['CopySceneID'] for row in catalog if not row['SceneClassCount']],
        'XiuZhen_requirements_without_direct_SceneClass': {
            i: cultivation[i] for i in sorted(copies) if not by_copy[i] and cultivation[i]},
        'CopyScene_with_direct_class': sum(row['SceneClassCount'] > 0 for row in catalog),
        'IsOpen_counts': dict(Counter(row['IsOpen'] for row in catalog)),
        'CopyScene_missing_positive_RuleID': [row['CopySceneID'] for row in catalog if row['RuleID'] > 0 and not row['Rule_Id']],
        'CopyScene_with_no_positive_RuleID': [row['CopySceneID'] for row in catalog if row['RuleID'] <= 0],
        'CopyScene_distinct_rules_referenced': len({row['RuleID'] for row in catalog if row['Rule_Id']}),
        'CopySceneRule_with_resolved_BonusID': sum(0 < r['m_BonusID'] and r['m_BonusID'] in data['CopySceneBonus'] for r in rules.values()),
        'CopySceneRule_missing_positive_BonusID': [i for i, r in rules.items() if 0 < r['m_BonusID'] and r['m_BonusID'] not in data['CopySceneBonus']],
        'SceneRules_referenced': len({row['SceneRuleID'] for row in details}),
        'SceneClass_missing_SceneRule': [row['SceneClassID'] for row in details if not row['SceneRuleFound']],
        'SceneClass_Types': dict(Counter(row['Type'] for row in details)),
        'SceneResource_joined': len({row['SceneResource'] for row in details}),
        'SceneClass_uses_SourceSceneClass': sum(row['SourceSceneClass'] > 0 for row in details),
        'SourceSceneClass_count': len(source_class_ids),
        'SceneClasses_with_self_SourceSceneClass': sum(row['SourceSceneClass'] == row['SceneClassID'] for row in details),
        'SourceSceneClass_missing': sorted(source_class_ids - scenes.keys()),
        'SceneClasses_with_missing_SourceSceneClass': [row['SceneClassID'] for row in details
                                                        if row['SourceSceneClass'] > 0 and not row['SourceSceneClassFound']],
        'SceneClass_with_area_candidates': sum(bool(row['SceneBlockAreaIDs']) for row in details),
        'SceneClass_with_exact_block_slot': sum(row['HasBlockInfoSlot'] for row in details),
        'SceneClass_with_builtin_scenes': [row['SceneClassID'] for row in details if row['EmbeddedUnityScene']],
        'SceneClass_with_direct_SceneNpc': sum(row['SceneNpcCount'] > 0 for row in details),
        'SceneNpc_rows_in_SceneClass': sum(row['SceneNpcCount'] for row in details),
        'SourceSceneClass_with_SceneNpc': sum(npcs[i] > 0 for i in source_class_ids),
        'Distinct_source_SceneNpc_rows': sum(npcs[i] for i in source_class_ids),
        'ScenePath_rows_in_distinct_scene_resources': sum(paths[i] for i in {row['SceneResource'] for row in details}),
        'Distinct_SceneResource_with_ScenePath': sum(paths[i] > 0 for i in {row['SceneResource'] for row in details}),
        'SceneClass_without_poles_reference': sorted(row['SceneClassID'] for row in details if not row['NavigationCount']),
        'dungeon_scene_assets': count_status(scene_paths, indexes),
        'dungeon_SceneResource_ResName_assets': count_status(
            (p for p, r in geom_sources.items() if 'SceneResource.ResName' in r['sources']), indexes),
        'dungeon_dependencies_non_scene': count_status(set(geom_sources) - scene_paths, indexes),
        'dungeon_unindexed_scene_explicit': sorted(p for p in scene_paths if status(p, indexes) == 'unindexed'
                                                  and geom_sources[p]['sources'] != {'low variant of SceneBlock reference'}),
        'dungeon_unindexed_scene_derived_low': sorted(p for p in scene_paths if status(p, indexes) == 'unindexed'
                                                     and geom_sources[p]['sources'] == {'low variant of SceneBlock reference'}),
        'dungeon_navigation': count_status(nav_sources, indexes),
        'all_SceneResource_and_BlockInfo_navigation': count_status(all_nav_paths, indexes),
        'catalog_with_puffer_geometry_or_dependency': sum(row['geometry_in_puffer'] > 0 for row in catalog),
        'catalog_with_puffer_scene': sum(row['scene_in_puffer'] > 0 for row in catalog),
        'catalog_with_puffer_navigation': sum(row['navigation_in_puffer'] > 0 for row in catalog),
        'catalog_with_unindexed_geometry': sum(row['geometry_unindexed'] > 0 for row in catalog),
        'catalog_with_unindexed_navigation': sum(row['navigation_unindexed'] > 0 for row in catalog),
        'all_unity_bundles': len(manifest),
        'all_unity_missing_apk': len(remaining),
        'all_unity_scene_bundles': count_status(unity_scene_paths, indexes),
        'all_unity_scene_missing_apk': len(unity_scene_paths - indexes[0]),
        'all_puffer_ids': len(puffer),
        'all_puffer_matched_unity_missing': len(remaining & puffer.keys()),
        'built_in_scene_names': sorted(built_in),
    }
    return catalog, details, asset_rows, summary


def write_rows(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=tuple(rows[0]), delimiter='\t', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def audit(apk_name, reference, output_dir):
    layouts = load_layouts(reference)
    with zipfile.ZipFile(apk_name) as apk:
        indexes = asset_indexes(apk)
        archive = UnityPy.load(apk.read(TABLE_MEMBER))
    editions = ('JD', 'HJ')
    result = {'source': str(apk_name.resolve()), 'table_bundle': TABLE_MEMBER, 'manifest_bundle': MANIFEST_MEMBER}
    report_rows = {name: [] for name in ('copy-scenes', 'copy-scene-classes', 'scene-asset-evidence')}
    for edition in editions:
        data, tables = decode_edition(archive, layouts, edition)
        puffer = {canonical(row['m_FilePath']): (i, row['m_FilePath']) for i, row in data['PufferFilesSetting'].items()}
        assert len(puffer) == len(data['PufferFilesSetting'])
        catalog, scenes, paths, summary = join_edition(edition, data, (*indexes, puffer))
        assert len(catalog) == len(data['CopyScene'])
        report_rows['copy-scenes'].extend(catalog)
        report_rows['copy-scene-classes'].extend(scenes)
        report_rows['scene-asset-evidence'].extend(paths)
        result[edition] = {'tables': tables, **summary}
    assert len({(row['edition'], row['CopySceneID']) for row in report_rows['copy-scenes']}) == len(report_rows['copy-scenes'])
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in report_rows.items():
        write_rows(output_dir / f'{name}.tsv', rows)
    (output_dir / 'summary.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    for edition in editions:
        print(edition, result[edition]['CopyScene_catalog'], result[edition]['SceneClasses_joined'], result[edition]['dungeon_scene_assets'], result[edition]['dungeon_navigation'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apk', type=Path, required=True)
    parser.add_argument('--reference-schema', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    audit(args.apk, args.reference_schema, args.output_dir)
