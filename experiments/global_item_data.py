"""Read Global JD item parameters from local text tables."""

import csv


def read_selected_rows(directory, table, fields, wanted):
    if not wanted:
        return {}

    name = f"{table}_JD.txt"
    selected = {}
    with (directory / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = rows.fieldnames or ()
        if len(set(header)) != len(header) or not {"Id", *fields}.issubset(header):
            raise ValueError(f"{name} has unexpected columns")
        for row in rows:
            key = row["Id"]
            if key not in wanted:
                continue
            if key in selected or None in row or any(not row[field] for field in fields):
                raise ValueError(f"{name} has an invalid or duplicate row for ID {key}")
            selected[key] = {field: row[field] for field in fields}
    return selected


def require_rows(table, rows, wanted):
    missing = wanted - rows.keys()
    if missing:
        raise ValueError(f"{table}_JD.txt has no rows for IDs {', '.join(sorted(missing))}")


def backpack_from_tables(directory, selection):
    """Expand selected IDs and grant binding into a standard backpack profile."""
    if not isinstance(selection, dict) or selection.keys() != {"slots", "items"}:
        raise ValueError("A table-backed backpack requires slots and items")
    items = selection["items"]
    if not isinstance(items, dict) or any(
        not isinstance(key, str) or not key.isascii() or not key.isdecimal()
        or key.startswith("0") or not isinstance(entry, dict)
        or entry.keys() != {"bound"} or type(entry["bound"]) is not bool
        for key, entry in items.items()
    ):
        raise ValueError("Table-backed items require canonical IDs and a bound flag")

    common_fields = ("MaxStackSize", "CanUse", "MinLevelRequire", "MaxLevelRequire",
                     "NeedXiuZhenLv", "IsSeasonLimit", "ProfessionRequire", "SexReq")
    common = read_selected_rows(directory, "CommonItem", common_fields, items)
    require_rows("CommonItem", common, items.keys())
    use_fields = ("ScriptId", "IsSkillUse", "ConsumeFlag", "UseParamA", "UseParamB", "CoolDownId")
    uses = read_selected_rows(directory, "UsableItem", use_fields, items)
    healing = {
        key: use for key, use in uses.items()
        if (use["ScriptId"], use["IsSkillUse"], use["ConsumeFlag"], use["UseParamA"]) == ("202", "0", "1", "1")
        and (common[key]["CanUse"], common[key]["NeedXiuZhenLv"], common[key]["IsSeasonLimit"],
             common[key]["ProfessionRequire"], common[key]["SexReq"]) == ("1", "-1", "0", "-1", "-1")
    }
    cooldown_ids = {row["CoolDownId"] for row in healing.values()}
    cooldowns = read_selected_rows(directory, "CoolDownTimeInfo", ("CDTime",), cooldown_ids)
    require_rows("CoolDownTimeInfo", cooldowns, cooldown_ids)

    result = {}
    for key, entry in items.items():
        row = common[key]
        item = {"max_stack": int(row["MaxStackSize"]), "bound": entry["bound"]}
        if key in healing:
            use = healing[key]
            cooldown_id = use["CoolDownId"]
            item.update(restore_hp=int(use["UseParamB"]), cooldown_id=int(cooldown_id),
                        cooldown_ms=int(cooldowns[cooldown_id]["CDTime"]),
                        min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
        result[key] = item
    return {"slots": selection["slots"], "items": result}
