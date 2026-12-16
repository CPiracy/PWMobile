#!/usr/bin/env python3
"""Audit the static scene dependencies of every RU and Global CopyScene row."""

import argparse
from collections import Counter, defaultdict
import csv
import functools
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import sys
import zipfile


PROFILES = ('ASTC', 'PVRETC')
MODES = ('JD', 'HJ')
PACKAGES = {'Update': 'UpdateResPackage', 'SubUpdate': 'SubResPackage', 'PufUpdate': 'PufResPackage'}
TABLES = ('CopyScene', 'CopySceneRule', 'CopySceneOpen', 'CopySceneBonus',
          'CopySceneEnterCount', 'CountResetInfo', 'CopysceneDifficultySelect', 'SceneClass',
          'SceneResource', 'SceneBlockArea', 'SceneBlockInfo', 'SceneRule', 'GEDMapBlock',
          'ActivityInfo', 'TeamPlatform')
SCENE_FIELDS = ('SceneResource', 'SceneRuleID', 'Type', 'IsOriginalWorldLoad',
                'IsBigWorldLoad', 'IsBattleWorldLoad', 'BlockID', 'CopySceneID', 'SourceSceneClass')
PLACEHOLDERS = ('_block_0', '_block_0_b', '_block__b')
COPY_FIELDS = ('IsOpen', 'OpenID', 'ResetID', 'RuleID', 'ActivenessIndex', 'EnterMode', 'EnterSubMod',
               'IsShowStatisticsData', 'IsShowLethalDamageInfo', 'UnlockFunctionID', 'ClearTeamTarget',
               'OpenNavigation', 'CanAttackTarMinDis', 'CopySceneEnterCountId',
               'IsMarryAutoConfirmEnter', 'DifficultySelect')


def canonical(path):
    return (path.replace('\\', '/').casefold().lstrip('/').removeprefix('assets/')
            .removeprefix('resdata/').removeprefix('sub_resdata/'))


def scene_path(name):
    normalized = name.replace('\\', '/').casefold()
    stem = normalized.rsplit('/', 1)[-1].removesuffix('.unity')
    if not stem:
        return ''
    folder = 'block' if ('_block' in normalized or '_base' in normalized) else 'single'
    return f'scene/{folder}/{stem}.data'


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def selected(row, fields):
    return {f: row['m_' + f] for f in fields if 'm_' + f in row}


def table_fields(schema, name):
    start = schema.index(f'public class Tab_{name} //')
    return re.findall(r'\[SerializeField\]\s+(?:private|public) (\S+) (m_\w+);',
                      schema[start:schema.index('\n}', start)])


def read_table(archive, schema, table, mode):
    from UnityPy.streams import EndianBinaryReader

    fields = table_fields(schema, table)
    name = f'Tab_{table}{mode}_Data'
    member = 'assets/game/bundle/table/' + name.lower() + '.asset'
    obj = archive.container[member].deref()
    body = obj.get_raw_data()
    reader = EndianBinaryReader(body, endian=obj.reader.endian)
    reader.Position = 28
    assert reader.read_aligned_string() == name
    ids = reader.read_int_array()
    assert reader.read_int() == len(ids) == len(set(ids))
    id_field = next(field for _, field in fields if field in ('m_Id', 'm_SceneID', 'm_ID'))
    read = {'int': reader.read_int, 'sbyte': reader.read_byte, 'bool': reader.read_boolean,
            'long': reader.read_long, 'short': reader.read_short,
            'float': reader.read_float, 'string': reader.read_aligned_string}
    values = {}
    for key in ids:
        row = {}
        for kind, field in fields:
            if kind.endswith('[]'):
                count = reader.read_int()
                assert 0 <= count <= (len(body) - reader.Position) // 4
                row[field] = [read[kind[:-2]]() for _ in range(count)]
            else:
                row[field] = read[kind]()
                if kind in ('sbyte', 'bool', 'short'):
                    reader.align_stream()
        assert row[id_field] == key, (table, key, row[id_field])
        values[key] = row
    assert reader.Position == len(body), (table, reader.Position, len(body))
    return values, {'records': len(values), 'bytes': len(body), 'sha256': sha256(body)}


class BundleGraph:
    def __init__(self, unity_manifest):
        self.names = {ident: canonical(name) for ident, name in unity_manifest.AssetBundleNames}
        self.ids = {name: ident for ident, name in self.names.items()}
        self.edges = {ident: tuple(entry.AssetBundleDependencies)
                      for ident, entry in unity_manifest.AssetBundleInfos}
        assert len(self.names) == len(self.ids) and self.names.keys() == self.edges.keys()

    @functools.lru_cache(maxsize=None)
    def closure(self, root):
        known, unrecognized = set(), set()
        nodes = [self.ids[root]] if root in self.ids else []
        visited = set()
        while nodes:
            ident = nodes.pop()
            if ident in visited:
                continue
            visited.add(ident)
            if ident in self.names:
                known.add(self.names[ident])
                nodes.extend(self.edges[ident])
            else:
                unrecognized.add(ident)
        return known, unrecognized


def read_apk(apk_path, dump_path):
    import UnityPy

    with zipfile.ZipFile(apk_path) as apk:
        embedded = {canonical(name) for name in apk.namelist()
                    if name.casefold().startswith(('assets/resdata/', 'assets/map/'))}
        table_body = apk.read('assets/ResData/common/table.data')
        manifest_body = apk.read('assets/ResData/ResData')
        built = (item.read().scenes for item in UnityPy.load(apk.read('assets/bin/Data/globalgamemanagers')).objects
                 if item.type.name == 'BuildSettings')
        built_in = sorted(Path(scene).stem for scene in next(built))
        metadata_name = 'assets/bin/Data/Managed/Metadata/global-metadata.dat'
        metadata_digest = sha256(apk.read(metadata_name))
    dump_metadata = dump_path / 'global-metadata.dat'
    assert metadata_digest == sha256(dump_metadata.read_bytes())
    schema = (dump_path / 'out/dump.cs').read_text(encoding='utf-8-sig')
    archive = UnityPy.load(table_body)
    table_data, fingerprints = {}, {}
    for mode in MODES:
        table_data[mode], fingerprints[mode] = {}, {}
        for name in TABLES:
            table_data[mode][name], fingerprints[mode][name] = read_table(archive, schema, name, mode)
    manifest = next(obj.read() for obj in UnityPy.load(manifest_body).objects
                    if obj.type.name == 'AssetBundleManifest')
    return (embedded, BundleGraph(manifest), built_in, table_data,
            {'table_bundle_sha256': sha256(table_body), 'manifest_sha256': sha256(manifest_body),
             'metadata_sha256': metadata_digest, 'tables': fingerprints})


def read_indexes(profile_dir, verify_payload_md5):
    sources = defaultdict(list)
    overlays = {}
    checks = {}
    for catalog, package in PACKAGES.items():
        root = profile_dir / package
        index_file = root / (catalog + '.info')
        index_body = index_file.read_bytes()
        entries = json.loads(index_body)
        checks[catalog] = {'records': len(entries), 'sha256': sha256(index_body),
                           'bytes': sum(entry['size'] for entry in entries.values()),
                           'payload_md5': 'all' if verify_payload_md5 else 'table-overlays'}
        for raw, entry in entries.items():
            name = canonical(raw)
            relative = PurePosixPath(raw.replace('\\', '/'))
            assert not relative.is_absolute() and '..' not in relative.parts and ':' not in raw, raw
            path = root / relative
            assert path.is_file() and entry['size'] == path.stat().st_size, path
            checksum = entry['md5'].casefold()
            if verify_payload_md5:
                with path.open('rb') as payload:
                    digest = hashlib.file_digest(payload, lambda: hashlib.md5(usedforsecurity=False))
                assert digest.hexdigest() == checksum, path
            sources[name].append((catalog, raw, entry['size'], checksum))
            filename = PurePosixPath(name).name
            for mode in MODES:
                suffix = '_' + mode.casefold() + '.txt'
                if not filename.endswith(suffix):
                    continue
                table = next((name for name in TABLES if name.casefold() == filename.removesuffix(suffix)), None)
                if table is None:
                    continue
                body = path.read_bytes()
                assert hashlib.md5(body, usedforsecurity=False).hexdigest() == checksum, path
                overlays[(catalog, raw)] = (table, mode, body)
    return sources, overlays, checks


def array_fields(column_rows, fields, count):
    return {field: [int(column_rows[f'{field}{i}']) for i in range(1, count + 1)] for field in fields}


def read_overlay(body, table, base):
    """Read the selected fields of a CDN table and compare them with the APK.

    Args:
        body: UTF-8 TSV contents, including the type and option rows.
        table: Client table name.
        base: Binary records indexed by row ID.

    Returns:
        Parsed records and evidence of their differences from the binary table.
    """
    stream = io.StringIO(body.decode('utf-8-sig'))
    rows = csv.DictReader(stream, delimiter='\t', quoting=csv.QUOTE_NONE)
    copy = {f for f in COPY_FIELDS if f in rows.fieldnames and 'm_' + f in next(iter(base.values()))}
    fields = {'CopyScene': sorted(copy), 'SceneClass': SCENE_FIELDS, 'CopySceneOpen': ('BeginDate', 'EndDate'),
              'GEDMapBlock': ('SceneClassId',), 'CopysceneDifficultySelect': (),
              'ActivityInfo': ('TeamPlateformID', 'GoBtn', 'MatchBtn'),
              'TeamPlatform': ('SceneID', 'ShowEnterScene')}[table]
    headers = {name.casefold(): name for name in rows.fieldnames}
    field_headers = {field: headers[field.casefold()] for field in fields}
    arrays = {'CopySceneOpen': (('WeekBegin', 'WeekEnd', 'SingleDoubleWeek'), 7),
              'CopysceneDifficultySelect': (('LayerDifficulty', 'NpcAttrDescID', 'DropDescID', 'CombatDescID'), 4)}
    entries = {}
    header_types = next(rows)
    header_options = next(rows)
    auxiliary = defaultdict(set)
    for row in rows:
        raw_id = (row['Id'] or '').strip()
        if not re.fullmatch(r'-?\d+', raw_id):
            continue
        ident = int(raw_id)
        assert ident not in entries, (table, ident)
        row_values = {field: int(row[header]) for field, header in field_headers.items()}
        if table in arrays:
            keys, count = arrays[table]
            row_values.update(array_fields(row, keys, count))
        entries[ident] = row_values
        if table == 'CopyScene' and 'ScriptID' in row and int(row['ScriptID']) > 0:
            auxiliary['positive_script_ids'].add(ident)
    common = entries.keys() & base.keys()
    differences = {ident: {f: {'apk': base[ident]['m_' + f], 'tsv': value}
                           for f, value in entries[ident].items() if value != base[ident]['m_' + f]}
                   for ident in sorted(common)}
    differences = {ident: change for ident, change in differences.items() if change}
    return entries, {'sha256': sha256(body), 'records': len(entries), 'common': len(common),
                     'apk_only': sorted(base.keys() - common), 'tsv_only': sorted(entries.keys() - common),
                     'compared_fields': [*fields, *arrays.get(table, ([], 0))[0]],
                     'changed_rows': differences, 'technical_signature': sha256(json.dumps(entries, sort_keys=True).encode()),
                     'script_header': {k: item['ScriptID'] for k, item in
                                       (('type', header_types), ('options', header_options)) if 'ScriptID' in item},
                     'positive_script_rows': len(auxiliary['positive_script_ids'])}


def dataset_variants(embedded, overlays, mode):
    # Keep a binary baseline even when a publisher overlay parses to the same technical values.
    parsed = defaultdict(dict)
    overlay_details = {}
    for (_, raw), (table, overlay_mode, body) in overlays.items():
        if mode != overlay_mode:
            continue
        locale = PurePosixPath(raw).parent.parent.name if raw.count('/') >= 3 else 'default'
        values, evidence = read_overlay(body, table, embedded[table])
        overlay_details[raw] = evidence
        assert table not in parsed[locale]
        parsed[locale][table] = values

    candidates = {'APK': embedded}
    for locale, tables in parsed.items():
        new_tables = embedded.copy()
        for table, rows in tables.items():
            new_tables[table] = {ident: embedded[table].get(ident, {}) |
                                {'m_' + field: value for field, value in row.items()}
                                for ident, row in rows.items()}
        candidates[locale] = new_tables
    groups = []
    for label, tables in candidates.items():
        for labels, prior in groups:
            if tables == prior:
                labels.append(label)
                break
        else:
            groups.append(([label], tables))
    return groups, overlay_details


def rule_link(reference, table):
    if reference <= 0:
        return 'default-or-unspecified'
    return 'present' if reference in table else 'missing-row'


def poles_reference(scene, resource, block):
    source_id = scene['m_SourceSceneClass']
    resource_poles = resource['m_ScenePolesInfo']
    if scene['m_BlockID'] >= 0 and block is None:
        return '', 'missing-block-row', None
    if block is not None:
        for slot, block_class in enumerate(block['m_SceneClassId']):
            if block_class != source_id or slot >= len(block['m_ScenePolesInfo']):
                continue
            name = block['m_ScenePolesInfo'][slot]
            bounds = [block['m_' + v][slot] for v in ('LengthX', 'LengthZ', 'OffsetX', 'OffsetZ')]
            return f'map/{canonical(name)}' if name else '', 'block-slot' if name else 'empty-block-slot', [slot, *bounds]
    label = ('resource-fallback' if block else 'resource') if resource_poles else ('empty-resource-fallback' if block else 'empty-resource')
    return f'map/{canonical(resource_poles)}' if resource_poles else '', label, None


def availability(paths, graph, sources, embedded):
    files, unknown = set(), set()
    for path in paths:
        adjacent, unresolved = graph.closure(path)
        files.update(adjacent)
        files.add(path)
        unknown.update(unresolved)
    absent = sorted(files - sources.keys() - embedded)
    roots = set(paths)
    return {'roots': sorted(roots), 'files': len(files),
            'missing_roots': sorted(roots.intersection(absent)),
            'missing_dependencies': sorted(set(absent) - roots),
            'unknown_dependency_ids': sorted(unknown),
            'bundle_roots_without_manifest': sorted(root for root in roots
                                                    if root.endswith('.data') and root not in graph.ids),
            'source_counts': dict(Counter('APK' if path in embedded else '+'.join(sorted({x[0] for x in sources[path]}))
                                          for path in files if path in embedded or path in sources))}


def incomplete(result):
    return any(result[field] for field in ('missing_roots', 'missing_dependencies', 'unknown_dependency_ids',
                                          'bundle_roots_without_manifest'))


def scene_audit(scene_id, scene, tables, area_groups, graph, sources, embedded, built_in):
    scene_fields = selected(scene, SCENE_FIELDS)
    resource = tables['SceneResource'].get(scene_fields['SceneResource'])
    block_id = scene_fields['BlockID']
    block = tables['SceneBlockInfo'].get(block_id)
    source_id = scene_fields['SourceSceneClass']
    result = {'scene_id': scene_id, **scene_fields, 'scene_rule_status': rule_link(scene_fields['SceneRuleID'], tables['SceneRule'])}
    if resource is None:
        return result | {'state': 'missing-scene-resource'}
    name = resource['m_ResName']
    poles, poles_source, bounds = poles_reference(scene, resource, block)
    areas = area_groups.get((scene_fields['SceneResource'], source_id), []) if block_id != -1 else []
    anchors = {scene_path(row['m_BlockName']) for _, row in areas if row['m_BlockName']}
    slots, placeholders = defaultdict(set), defaultdict(list)
    for area_id, row in areas:
        for index, child in enumerate(row['m_Scene']):
            if not child:
                continue
            slots['quality-gated' if 19 <= index <= 34 else 'always-if-area-selected'].add(child)
            if child.casefold() in PLACEHOLDERS:
                placeholders[child].append([area_id, index])

    root = scene_path(name)
    core = {p for p in (root, poles) if p}
    if name in built_in:
        core.discard(root)

    def area_dependencies(suffix):
        ordinary = {scene_path(child + suffix) for child in slots['always-if-area-selected']}
        gated = {scene_path(child + suffix) for child in slots['quality-gated']}
        return {'selected_areas': availability(core | ordinary, graph, sources, embedded),
                'all_quality_slots': availability(core | ordinary | gated, graph, sources, embedded)}

    normal = {'primary': availability(core, graph, sources, embedded), **area_dependencies('')}
    normal_state = ('main-path-undefined' if not name else 'primary-incomplete' if incomplete(normal['primary'])
                    else 'areas-incomplete' if incomplete(normal['selected_areas'])
                    else 'quality-slots-incomplete' if incomplete(normal['all_quality_slots'])
                    else 'closed-without-declared-poles' if not poles else 'closed')
    bindings = {'state': normal_state, 'resource_name': name, 'build_settings_exact_name': name in built_in,
                'poles': poles, 'poles_source': poles_source, 'block_slot_and_bounds': bounds,
                'block_info_exists': block is not None,
                'areas': [ident for ident, _ in areas], 'area_anchor_bundles': sorted(anchors),
                'anchors': availability(anchors, graph, sources, embedded),
                'placeholder_slots': dict(placeholders), 'normal': normal}
    if any(slots.values()):
        bindings['low_area_candidates'] = area_dependencies('_low')
    return result | bindings


def audit_group(tables, graph, sources, embedded, built_in):
    area_groups = defaultdict(list)
    for key, row in tables['SceneBlockArea'].items():
        area_groups[(row['m_SceneResourceId'], row['m_SceneClassId'])].append((key, row))
    copies_by_id = defaultdict(list)
    scene_rows = []
    for ident, row in sorted(tables['SceneClass'].items()):
        if row['m_CopySceneID'] <= 0:
            continue
        record = scene_audit(ident, row, tables, area_groups, graph, sources, embedded, built_in)
        scene_rows.append(record)
        copies_by_id[row['m_CopySceneID']].append(record)

    for ident, copy in sorted(tables['CopyScene'].items()):
        copy_values = selected(copy, COPY_FIELDS)
        rule_id = copy_values['RuleID']
        rule = tables['CopySceneRule'].get(rule_id, {})
        difficulty = tables['CopysceneDifficultySelect'].get(ident, {})
        seen_scenes = copies_by_id[ident]
        states = dict(Counter(scene['state'] for scene in seen_scenes))
        yield {'copy_id': ident, **copy_values,
               'rule_status': rule_link(rule_id, tables['CopySceneRule']),
               'rule_min_level': rule.get('m_MinLv'), 'bonus_id': rule.get('m_BonusID'),
               'bonus_status': rule_link(rule.get('m_BonusID', -1), tables['CopySceneBonus']),
               'open_status': rule_link(copy['m_OpenID'], tables['CopySceneOpen']),
               'reset_status': rule_link(copy['m_ResetID'], tables['CountResetInfo']),
               'enter_count_status': rule_link(copy['m_CopySceneEnterCountId'], tables['CopySceneEnterCount']),
               'difficulty_settings': 'present-for-copy-id' if difficulty else 'none-for-copy-id',
               'difficulty_layers': difficulty.get('m_LayerDifficulty', []),
               'scene_ids': [scene['scene_id'] for scene in seen_scenes], 'scene_state_counts': states,
               'scenes': seen_scenes}

    for missing in sorted(copies_by_id.keys() - tables['CopyScene'].keys()):
        yield {'copy_id': missing, 'missing_copy_definition': True,
               'scene_ids': [row['scene_id'] for row in copies_by_id[missing]], 'scenes': copies_by_id[missing]}


def activity_scene_class_aliases(tables, copy_ids_without_direct_scene):
    """Trace activity cards whose target class shares an unrelated CopyScene ID.

    Args:
        tables: Client records keyed by table name and numeric row ID.
        copy_ids_without_direct_scene: CopyScene IDs without a direct SceneClass reference.

    Returns:
        Static card routes with their actual CopyScene IDs and button flags.
    """
    orphan_ids = set(copy_ids_without_direct_scene)
    routes = []
    for activity_id, activity in sorted(tables['ActivityInfo'].items()):
        platform_id = activity['m_TeamPlateformID']
        platform = tables['TeamPlatform'].get(platform_id)
        if platform is None:
            continue
        scene_id = platform['m_SceneID']
        if scene_id not in orphan_ids or scene_id not in tables['SceneClass']:
            continue
        copy_id = tables['SceneClass'][scene_id]['m_CopySceneID']
        if copy_id not in tables['CopyScene']:
            continue
        routes.append({
            'activity_id': activity_id,
            'team_platform_id': platform_id,
            'scene_class_id': scene_id,
            'copy_scene_id': copy_id,
            'go_button': activity['m_GoBtn'],
            'match_button': activity['m_MatchBtn'],
            'show_enter_scene': platform['m_ShowEnterScene'],
        })
    return routes


def group_results(rows, tables, sources, graph):
    """Summarize geometry and static activity routes for one client dataset.

    Args:
        rows: CopyScene audit rows.
        tables: Client records keyed by table name and numeric row ID.
        sources: CDN index entries by canonical asset path.
        graph: Unity manifest dependency graph.

    Returns:
        Summary counters, identifiers and examples for the report.
    """
    scenes = [scene for row in rows for scene in row['scenes']]
    both_states = ('closed', 'closed-without-declared-poles')
    closure_stats = Counter()
    for scene in scenes:
        for variant in ('normal', 'low_area_candidates'):
            for scope, availability_result in scene.get(variant, {}).items():
                status = 'incomplete' if incomplete(availability_result) else 'closed'
                closure_stats[f'{variant}_{scope}_{status}'] += 1
    labels = Counter('no-direct-scene' if not row['scenes'] else
                     'all-scenes-closed' if all(scene['state'] in both_states for scene in row['scenes']) else
                     'some-scenes-closed' if any(scene['state'] in both_states for scene in row['scenes']) else
                     'no-scene-closed' for row in rows)
    examples = defaultdict(list)
    for row in rows:
        for scene in row['scenes']:
            if len(examples[scene['state']]) < 4:
                examples[scene['state']].append([row['copy_id'], scene['scene_id'], scene.get('resource_name'), scene.get('poles')])
    copy_ids_without_direct_scene = [row['copy_id'] for row in rows if not row['scenes']]
    return {'copy_count': len(tables['CopyScene']), 'scene_class_count': len(tables['SceneClass']),
            'positive_scene_class_count': len(scenes), 'copy_geometry_classes': dict(labels),
            'copy_ids_without_direct_scene': copy_ids_without_direct_scene,
            'activity_scene_class_aliases': activity_scene_class_aliases(tables, copy_ids_without_direct_scene),
            'scene_classes_without_copy_definition': [row['copy_id'] for row in rows if row.get('missing_copy_definition')],
            'scene_states': dict(Counter(scene['state'] for scene in scenes)),
            'closure_counts': dict(closure_stats),
            'scene_rule_states': dict(Counter(scene['scene_rule_status'] for scene in scenes)),
            'copy_rule_states': dict(Counter(row['rule_status'] for row in rows if 'rule_status' in row)),
            'copy_open_states': dict(Counter(row['open_status'] for row in rows if 'open_status' in row)),
            'copy_reset_states': dict(Counter(row['reset_status'] for row in rows if 'reset_status' in row)),
            'copy_bonus_states': dict(Counter(row['bonus_status'] for row in rows if 'bonus_status' in row)),
            'copy_rule_ids_nonpositive': [row['copy_id'] for row in rows if row.get('RuleID', 0) <= 0],
            'by_poles_source': dict(Counter(scene.get('poles_source', 'unknown') for scene in scenes)),
            'copy_ids_without_any_poles': [row['copy_id'] for row in rows if row['scenes'] and
                                         not any(scene.get('poles') for scene in row['scenes'])],
            'matched_area_scene_classes_and_intro': [[scene['scene_id'], scene['CopySceneID'], scene['SourceSceneClass'], len(scene['areas'])]
                                                    for scene in scenes if scene.get('areas')],
            'copy_ids_with_placeholder_paths': sorted({row['copy_id'] for row in rows
                                                       if any(scene.get('placeholder_slots') for scene in row['scenes'])}),
            'missing_normal_primary_files': sorted({file for scene in scenes if 'normal' in scene
                                                    for field in ('missing_roots', 'missing_dependencies')
                                                    for file in scene['normal']['primary'][field]}),
            'missing_normal_area_files': sorted({file for scene in scenes if 'normal' in scene
                                                 for field in ('missing_roots', 'missing_dependencies')
                                                 for file in scene['normal']['all_quality_slots'][field]}),
            'examples': dict(examples), 'manifest_bundle_paths': len(graph.ids),
            'indexed_paths': len(sources)}


def write_rows(destination, stem, rows):
    with (destination / f'{stem}.jsonl').open('w', encoding='utf-8', newline='\n') as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    with (destination / f'{stem}.tsv').open('w', encoding='utf-8-sig', newline='') as output:
        writer = csv.writer(output, delimiter='\t', lineterminator='\n')
        writer.writerow(('CopyScene', 'IsOpen', 'RuleID', 'RuleLink', 'OpenID', 'OpenLink', 'EnterMode', 'EnterSubMod',
                         'DifficultySelect', 'DifficultyLayers', 'SceneClass', 'SceneResource', 'Bundle', 'Poles', 'SceneState',
                         'Areas', 'MissingNormalPrimary', 'MissingNormalAreas', 'MissingLowAreaCandidates'))
        for row in rows:
            for scene in row['scenes'] or [{}]:
                normal = scene.get('normal', {})
                low_areas = scene.get('low_area_candidates', {})
                def missing(variant, scope):
                    a = variant.get(scope, {})
                    return ';'.join(a.get('missing_roots', []) + a.get('missing_dependencies', []))
                writer.writerow((row['copy_id'], row.get('IsOpen'), row.get('RuleID'), row.get('rule_status'),
                                 row.get('OpenID'), row.get('open_status'), row.get('EnterMode'), row.get('EnterSubMod'),
                                 row.get('DifficultySelect'), ','.join(map(str, row.get('difficulty_layers', []))),
                                 scene.get('scene_id'), scene.get('SceneResource'), scene_path(scene.get('resource_name', '')),
                                 scene.get('poles'), scene.get('state', 'no-direct-scene'),
                                 ','.join(map(str, scene.get('areas', []))), missing(normal, 'primary'),
                                 missing(normal, 'all_quality_slots'), missing(low_areas, 'all_quality_slots')))


def inspect_primary_bundles(apk_path, profile_dir, sources, roots):
    import UnityPy

    report = {}
    with zipfile.ZipFile(apk_path) as apk:
        members = {canonical(name): name for name in apk.namelist()
                   if name.casefold().startswith('assets/resdata/')}
        for root in sorted(roots):
            inputs = [(catalog, profile_dir / PACKAGES[catalog] / raw.replace('\\', '/'))
                      for catalog, raw, _, _ in sources.get(root, ())]
            if root in members:
                inputs.append(('APK', None))
            files = []
            for catalog, path in inputs:
                record = {'source': catalog}
                try:
                    payload = str(path) if path is not None else apk.read(members[root])
                    archive = UnityPy.load(payload)
                    objects = list(archive.objects)
                    record['objects'] = dict(sorted(Counter(obj.type.name for obj in objects).items()))
                    record['streamed_scene'] = any(
                        bundle.read().m_IsStreamedSceneAssetBundle
                        for bundle in objects if bundle.type.name == 'AssetBundle')
                except Exception as error:
                    record['error'] = type(error).__name__
                files.append(record)
            report[root] = files
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--region', choices=('Global', 'RU'), required=True, help='label for the report')
    parser.add_argument('--version', required=True, help='client version label for the report')
    parser.add_argument('--apk', type=Path, required=True, help='unaltered Android APK')
    parser.add_argument('--dump', type=Path, required=True, help='directory with global-metadata.dat and out/dump.cs')
    parser.add_argument('--profile', metavar=('NAME', 'DIR'), nargs=2, action='append', required=True,
                        help='ASTC or PVRETC and its local CDN root with the three resource packages. Repeat as needed')
    parser.add_argument('--out', type=Path, required=True, help='directory for the report, JSONL and TSV files')
    parser.add_argument('--unitypy-path', type=Path, help='optional import directory for a preinstalled UnityPy')
    parser.add_argument('--verify-payload-md5', action='store_true',
                        help='also stream every listed payload to verify MD5. All sizes and overlay MD5 are checked by default')
    parser.add_argument('--inspect-primary-bundles', action='store_true',
                        help='read Unity objects from every available primary scene bundle')
    args = parser.parse_args()
    profiles = dict(args.profile)
    if len(profiles) != len(args.profile) or not profiles.keys() <= set(PROFILES):
        parser.error('specify each of ASTC and PVRETC at most once')
    args.out.mkdir(parents=True, exist_ok=True)
    if args.unitypy_path:
        sys.path.insert(0, str(args.unitypy_path))
    embedded, graph, built_in, tables, apk_evidence = read_apk(args.apk, args.dump)
    summary = {
        'version': args.version, 'apk': args.apk.name, 'apk_data': apk_evidence,
        'build_settings_exact_names': built_in, 'profiles': {},
        'closure_model': {
            'normal_primary': 'Unsuffixed SceneResource, resolved poles and Unity dependencies.',
            'normal_selected_areas': 'The primary set plus all blocks outside slots 19–34 of every matching area.',
            'normal_all_quality_slots': 'The selected set plus the performance-gated slots 19–34.',
            'low_area_candidates': 'Keep the primary set. Append _low to the area blocks when loadLowScene applies.',
            'main_low_suffix': 'The separate isSingle && !dynamicLoad branch is excluded. The coroutine initializes isSingle to false.',
        },
    }
    for profile, directory in profiles.items():
        profile_dir = Path(directory)
        files, overlays, index_info = read_indexes(profile_dir, args.verify_payload_md5)
        results = {'indexes': index_info, 'overlays': {}, 'datasets': {}}
        summary['profiles'][profile] = results
        roots = set()
        for mode in MODES:
            datasets, evidence = dataset_variants(tables[mode], overlays, mode)
            results['overlays'][mode] = evidence
            for names, dataset in datasets:
                stem = '-'.join((args.region, profile, mode, names[0]))
                rows = list(audit_group(dataset, graph, files, embedded, built_in))
                keys = [row['copy_id'] for row in rows]
                assert set(keys) >= dataset['CopyScene'].keys() and len(set(keys)) == len(keys)
                write_rows(args.out, stem, rows)
                statistical = group_results(rows, dataset, files, graph)
                results['datasets'][stem] = {'technical_locales': names, **statistical}
                print(stem, names, statistical['copy_geometry_classes'], statistical['scene_states'])
                if args.inspect_primary_bundles:
                    roots.update(root for row in rows for scene in row['scenes'] if 'normal' in scene
                                 for root in scene['normal']['primary']['roots'] if root.startswith('scene/'))
        if args.inspect_primary_bundles:
            bundles = inspect_primary_bundles(args.apk, profile_dir, files, roots)
            output = json.dumps(bundles, ensure_ascii=False, indent=2)
            (args.out / f'{args.region}-{profile}-primary-bundles.json').write_text(output + '\n', encoding='utf-8')
    report = json.dumps({args.region: summary}, ensure_ascii=False, indent=2)
    (args.out / 'summary.json').write_text(report + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
