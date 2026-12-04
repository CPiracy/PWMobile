#!/usr/bin/env python3
"""Audit client property names against dictionaries from local APK and cache files."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile


HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def load_dictionary(path):
    payload = path.read_bytes()
    lines = payload.decode("utf-8-sig").splitlines()
    if not lines or lines[0].split("\t") != ["Id", "Desc", "StrDictionary"]:
        raise ValueError(f"{path.name}: expected the StrDictionary TSV header")
    entries = {}
    for line in lines[1:]:
        key, *columns = line.split("\t", 2)
        key = key.strip()
        if not (key.isascii() and key.isdecimal()):
            continue
        if len(columns) != 2:
            raise ValueError(f"{path.name}: dictionary ID {key} has no text column")
        number = int(key)
        value = columns[1]
        if entries.setdefault(number, value) != value:
            raise ValueError(f"{path.name}: conflicting values for dictionary ID {number}")
    return entries, {"file": path.name, "ids": len(entries), "sha256": hashlib.sha256(payload).hexdigest()}


def label(dictionary, key):
    text = dictionary.get(key)
    if text is None:
        return {"status": "missing_key"}
    if not text.strip():
        return {"status": "blank", "text": text}
    if "缺字典" in text:
        return {"status": "error_marker", "text": text}
    return {"status": "present", "text": text, "contains_han": bool(HAN.search(text))}


def inspect(apk_path, schema_path, variant, dictionary_paths, extra_keys):
    from probe_resources import UnityPy, decoded_table

    schema = schema_path.read_text(encoding="utf-8-sig")
    with ZipFile(apk_path) as apk:
        resources = UnityPy.load(apk.read("assets/ResData/common/table.data"))
    rows, table = decoded_table(resources, schema, "PropertyShowType", variant)
    dictionaries = {locale: load_dictionary(path) for locale, path in dictionary_paths.items()}

    def localized(key):
        return {locale: label(dictionary, key) for locale, (dictionary, _) in dictionaries.items()}

    properties = []
    for key, row in rows.items():
        reference = row["m_NameDicID"]
        entry = {"property_id": key, "show_type": row["m_ShowType"], "is_show": row["m_IsShow"]}
        if reference.isascii() and reference.isdecimal():
            entry |= {"dictionary_id": int(reference), "labels": localized(int(reference))}
        else:
            entry["literal_reference"] = reference
        properties.append(entry)

    language_summary = {}
    for locale, (_, metadata) in dictionaries.items():
        names = [entry["labels"][locale] for entry in properties if "labels" in entry]
        language_summary[locale] = metadata | {
            "property_labels": dict(sorted(Counter(entry["status"] for entry in names).items())),
            "property_labels_with_han": sum(entry.get("contains_han", False) for entry in names),
        }
    return {
        "apk": apk_path.name, "variant": variant, "table": table, "dictionaries": language_summary,
        "properties": properties,
        "extra_labels": {key: localized(key) for key in sorted(set(extra_keys))},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="original Android APK")
    parser.add_argument("--types", type=Path, required=True, help="IL2CPP table type dump")
    parser.add_argument("--variant", choices=("JD", "HJ"), default="JD")
    parser.add_argument("--dictionary", metavar=("LOCALE", "PATH"), nargs=2, action="append", required=True)
    parser.add_argument("--key", type=int, action="append", default=[], help="extra UI dictionary ID to audit")
    args = parser.parse_args()
    dictionaries = {locale: Path(path) for locale, path in args.dictionary}
    if len(dictionaries) != len(args.dictionary):
        parser.error("dictionary locale names must be distinct")
    result = inspect(args.apk, args.types, args.variant, dictionaries, args.key)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
