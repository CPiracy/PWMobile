#!/usr/bin/env python3
"""Inventory Global gameplay references in an original APK and its IL2CPP type dump."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import file_digest
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from compare_il2cpp_message_ids import load_ids
from probe_resources import BUNDLE_PATH, SCENE_MANIFEST, EndianBinaryReader, UnityPy, sha256


TABLE_NAME = re.compile(r"Tab_(.+?)(JD|HJ)_Data")
TAB_CLASS = re.compile(r"^public class Tab_(\w+) // TypeDefIndex: (\d+)", re.M)
RESOURCE_PREFIX = "assets/ResData/"
COVERAGE_ROW = re.compile(r"^\| `(PW-[A-Z0-9-]+)` \| (Открыто|Частично|Проверено) \| ([^|]*) \| ([^|]*) \|")


def coverage(path):
    tables, messages = defaultdict(list), defaultdict(list)
    statuses = {}
    if path is not None:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if not line.startswith("| `PW-"):
                continue
            row = COVERAGE_ROW.match(line)
            if not row:
                raise ValueError(f"invalid coverage entry: {line}")
            check, status, table_refs, message_refs = row.groups()
            if check in statuses:
                raise ValueError(f"duplicate coverage entry: {check}")
            statuses[check] = status
            for refs, index in ((table_refs, tables), (message_refs, messages)):
                for reference in set(re.findall(r"`([A-Za-z0-9_]+)`", refs)):
                    index[reference].append(check)
        if not statuses:
            raise ValueError(f"{path}: no coverage entries")
    return tables, messages, statuses


def table_entry(path, pointer):
    obj = pointer.deref()
    if obj.type.name != "MonoBehaviour":
        raise ValueError(f"{path}: expected a MonoBehaviour")
    payload = obj.get_raw_data()
    reader = EndianBinaryReader(payload, endian=obj.reader.endian)
    reader.Position = 28
    name = reader.read_aligned_string()
    match = TABLE_NAME.fullmatch(name)
    if not match or path.rsplit("/", 1)[-1] != name.lower() + ".asset":
        raise ValueError(f"{path}: unexpected serialized table name {name!r}")
    table, variant = match.groups()
    if reader.Position == len(payload):
        return table, variant, name, obj.path_id, None
    count = reader.read_int()
    if not 0 <= count <= (len(payload) - reader.Position - 4) // 4:
        raise ValueError(f"{path}: invalid identifier count {count}")
    ids = reader.read_int_array(count)
    if reader.read_int() != count or len(set(ids)) != count:
        raise ValueError(f"{path}: inconsistent identifier arrays")
    return table, variant, name, obj.path_id, ids


def table_catalog(bundle, classes, checks, output):
    headers = ("table", "variant", "object", "asset_path", "path_id", "type_index",
               "header_status", "identifiers", "positive_identifiers", "coverage_checks")
    counts = Counter()
    table_names = set()
    with (output / "tables.tsv").open("w", encoding="utf-8", newline="") as tables, \
            (output / "row-identifiers.tsv.gz").open("wb") as compressed, \
            gzip.GzipFile(filename="", fileobj=compressed, mode="wb", mtime=0) as stream, \
            io.TextIOWrapper(stream, encoding="utf-8", newline="") as identifiers:
        table_writer = csv.writer(tables, dialect="excel-tab", lineterminator="\n")
        id_writer = csv.writer(identifiers, dialect="excel-tab", lineterminator="\n")
        table_writer.writerow(headers)
        id_writer.writerow(("table", "variant", "id"))
        for path, pointer in sorted(bundle.container.items()):
            table, variant, name, path_id, ids = table_entry(path, pointer)
            table_names.add(table)
            status = "name_only" if ids is None else "indexed"
            counts[variant] += 1
            counts[status] += 1
            table_writer.writerow((table, variant, name, path, path_id, classes.get(table), status,
                                   None if ids is None else len(ids),
                                   None if ids is None else sum(value > 0 for value in ids),
                                   ",".join(checks.get(table, ()))))
            if ids is not None:
                id_writer.writerows((table, variant, value) for value in ids)
                counts["row_identifiers"] += len(ids)
    unknown = checks.keys() - table_names
    if unknown:
        raise ValueError(f"coverage references unknown tables: {', '.join(sorted(unknown))}")
    return dict(counts, families=len(table_names), families_with_checks=len(checks))


def resource_catalog(apk, manifest, output):
    paths = {path for path in apk.namelist() if path.startswith(RESOURCE_PREFIX) and not path.endswith("/")}
    manifests = [obj.read() for obj in manifest.objects if obj.type.name == "AssetBundleManifest"]
    if len(manifests) != 1:
        raise ValueError("expected one Unity AssetBundleManifest")
    names = {path for _, path in manifests[0].AssetBundleNames}
    canonical = {path[len(RESOURCE_PREFIX):].lower(): path for path in paths}
    bundle_rows = []
    for path in sorted(names):
        name = path.lower()
        location = canonical.get(name) or canonical.get("sub_resdata/" + name)
        bundle_rows.append((path, location))
    tsv(output / "resources-in-apk.tsv", ("apk_path",), ((path,) for path in sorted(paths)))
    tsv(output / "unity-manifest.tsv", ("manifest_path", "apk_path_if_present"), bundle_rows)
    return {
        "resources_in_zip": len(paths),
        "ui_prefabs_in_zip": sum("/ui/prefab/" in path.lower() and path.endswith(".data") for path in paths),
        "unity_bundles": len(names),
        "unity_bundles_matched_in_zip": sum(bool(location) for _, location in bundle_rows),
    }


def tsv(path, headers, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, dialect="excel-tab", lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def inspect(apk_path, types_path, output, coverage_path):
    classes = dict(TAB_CLASS.findall(types_path.read_text(encoding="utf-8-sig")))
    messages = {name.removeprefix("PACKETID_"): number for name, number in load_ids(types_path).items()}
    table_checks, message_checks, statuses = coverage(coverage_path)
    unknown = message_checks.keys() - messages.keys()
    if unknown:
        raise ValueError(f"coverage references unknown messages: {', '.join(sorted(unknown))}")
    tsv(output / "messages.tsv", ("id", "direction", "symbol", "coverage_checks"),
        ((number, name[:2], name, ",".join(message_checks.get(name, ())))
         for name, number in sorted(messages.items(), key=lambda item: (item[1], item[0]))))
    with ZipFile(apk_path) as apk:
        tables = apk.read(BUNDLE_PATH)
        manifest = apk.read(SCENE_MANIFEST)
        metadata = apk.read("assets/bin/Data/Managed/Metadata/global-metadata.dat")
        source = {
            "apk": apk_path.name, "sha256": digest(apk_path), "zip_entries": len(apk.namelist()),
            "metadata_sha256": sha256(metadata), "types_sha256": digest(types_path),
            "tables": {"member": BUNDLE_PATH, "sha256": sha256(tables)}
            | table_catalog(UnityPy.load(tables), classes, table_checks, output),
            "resources": {"member": SCENE_MANIFEST, "sha256": sha256(manifest)}
            | resource_catalog(apk, UnityPy.load(manifest), output),
            "messages": dict(Counter(name[:2] for name in messages), with_checks=len(message_checks)),
            "coverage_checks": statuses,
        }
    (output / "sources.json").write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="original Global Android APK")
    parser.add_argument("--types", type=Path, required=True, help="IL2CPP dump.cs from that APK")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--coverage", type=Path, help="Markdown acceptance matrix with PW-* rows")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output_dir) as temporary:
        output = Path(temporary)
        inspect(args.apk, args.types, output, args.coverage)
        for path in output.iterdir():
            path.replace(args.output_dir / path.name)


if __name__ == "__main__":
    main()
