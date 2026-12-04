#!/usr/bin/env python3
"""Summarize potentially untranslated gameplay text in a saved Global JD cache."""

import argparse
from collections import Counter
import csv
from hashlib import md5
import json
from pathlib import Path
import re

from inspect_property_labels import HAN


TEXT_FIELDS = {
    "CommonItem": ("Name", "TipsClassDesc"),
    "CommonItemTips": ("Tips",),
    "SkillXmlBase": ("Name",),
    "BuffXmlData": ("Name", "BuffDes"),
    "UsableItem": ("Name", "UseTip"),
    "MisDictionary": ("Name", "MainUIDec", "TraceText0", "TraceText1", "TraceText2",
                      "ProgressText0", "ProgressText1", "ProgressText2"),
    "MisDialog": ("Content",),
    "NpcAttr": ("Name", "Title"),
    "NpcDialog": ("Dialog", "OptionText1", "OptionText2", "OptionText3", "OptionText4"),
    "TitleData": ("TitleName", "TitleDesc"),
    "RechargeNew": ("ProductName", "FirstLineDesc", "SecondLineDesc"),
}
GROUP_FIELDS = {
    "CommonItem": (("ClassID", "SubClassID", "ThirdClassID"),),
    "SkillXmlBase": (("SkillClassId",), ("TargetType",)),
    "MisBase": (("MisType",), ("LogicType",)),
    "NpcAttr": (("NpcType",),),
    "YuanBaoShop": (("CurrencyType",),),
    "RechargeNew": (("ProductType",),),
}
DICTIONARY_ERROR = re.compile(r"缺字典|ClientDictionary\s+ERROR\d*", re.I)


def inspect(package, manifest, locale, table, findings):
    member = f"ResData/{locale}/Table/{table}_JD.txt"
    path = package / member
    if not path.is_file():
        return {"status": "file_missing", "member": member}
    payload = path.read_bytes()
    expected = manifest.get(member)
    if not expected or expected["size"] != len(payload) or expected["md5"].lower() != md5(payload).hexdigest():
        raise ValueError(f"{member}: saved file does not match the Update.info record")
    rows = csv.reader(payload.decode("utf-8-sig").splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(rows)
    fields = {name: header.index(name) for name in TEXT_FIELDS.get(table, ())}
    groups = GROUP_FIELDS.get(table, ())
    positions = [tuple(header.index(name) for name in group) for group in groups]
    counts = {name: Counter() for name in fields}
    grouping = {"|".join(group): Counter() for group in groups}
    identifiers = set()
    for row in rows:
        if not row or not (row[0].isascii() and row[0].isdecimal() and int(row[0]) > 0):
            continue
        if len(row) != len(header) or row[0] in identifiers:
            raise ValueError(f"{member}: invalid row for ID {row[0]}")
        identifiers.add(row[0])
        for field, column in fields.items():
            text = row[column].strip()
            count = counts[field]
            count["blank" if not text else "nonblank"] += 1
            flags = {"dictionary_marker": bool(DICTIONARY_ERROR.search(text)),
                     "han": bool(HAN.search(text)), "numeric_literal": text.isascii() and text.isdecimal()}
            for flag, present in flags.items():
                if present:
                    count[flag] += 1
                    if flag == "dictionary_marker" or (flag == "han" and locale != "CN"):
                        findings.writerow((locale, table, row[0], field, flag))
        for name, columns in zip(grouping, positions, strict=True):
            grouping[name]["|".join(row[column] for column in columns)] += 1
    return {"status": "verified", "member": member, "ids": len(identifiers),
            "fields": counts, "groups": grouping}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-package", type=Path, required=True)
    parser.add_argument("--locale", action="append", required=True)
    parser.add_argument("--findings", type=Path, required=True, help="write flagged IDs without copying their text")
    args = parser.parse_args()
    manifest = json.loads((args.update_package / "Update.info").read_bytes())
    tables = sorted(TEXT_FIELDS.keys() | GROUP_FIELDS.keys())
    with args.findings.open("w", encoding="utf-8", newline="") as stream:
        findings = csv.writer(stream, dialect="excel-tab", lineterminator="\n")
        findings.writerow(("locale", "table", "id", "field", "flag"))
        report = {locale: {table: inspect(args.update_package, manifest, locale, table, findings)
                           for table in tables} for locale in dict.fromkeys(args.locale)}
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
