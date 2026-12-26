"""Read Global JD item parameters from local text tables."""

import csv
from dataclasses import replace

from pwm.game import global_study_bag
from pwm.game.global_chat_frames import CHAT_FRAME_ITEM, FRAME_SECONDS, UNLOCKED_STYLE
from pwm.game.global_equipment import MAX_EQUIPMENT_SLOT, RING_SLOTS, STARPLATE_SLOT, WEAPON_SLOT
from pwm.game.global_inventory import (
    AUTO_USE_A_SHARDS,
    AUTO_USE_BOUNTY,
    AUTO_USE_DRAGON_TREASURE,
    AUTO_USE_EXP_RUNES,
    AUTO_USE_LOW_GRADE_SHARDS,
    AUTO_USE_PAPERCLIP,
    AUTO_USE_TALISMAN_SHARDS,
    MAX_ITEM_INTEGER,
    EquipmentRule,
    EquipmentSetRule,
    parse_bag,
    positive_item_integer,
)
from pwm.game.global_mount_skins import FASHION_COLOR_SLOTS, MountSkin, parse_mount_skin_profile
from pwm.game.global_shop import BOUNTY_ORDERS, GED_COIN, HONOR_COIN, SILVER_COIN

AP_POTION_SCRIPT = "283"
CONTRIBUTION_SCRIPT = "232"
CURRENCY_ITEM_SCRIPT = "233"
HONOR_SCRIPT = "276"
DRAGON_TREASURE_SCRIPT = "4813"
BOUNTY_SCRIPT = "289"
EXP_RUNE_SCRIPT = "334"
REPUTATION_SCRIPT = "265"
SPIRIT_PILL_SCRIPT = "4025"
DIVINITY_PILL_SCRIPT = "4753"
FASHION_ITEM_SCRIPT = "221"
ITEM_WALLET_CURRENCIES = {"0", "1", "2", "3", "4"}


def read_selected_rows(directory, table, fields, wanted, *, optional=(), optional_blank=()):
    if not wanted:
        return {}

    name = f"{table}_JD.txt"
    selected = {}
    with (directory / name).open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = rows.fieldnames or ()
        if len(set(header)) != len(header) or not {"Id", *fields}.issubset(header):
            raise ValueError(f"{name} has unexpected columns")
        fields += tuple(field for field in optional if field in header)
        selected_fields = fields + tuple(field for field in optional_blank if field in header)
        for row in rows:
            key = row["Id"]
            if key not in wanted:
                continue
            if key in selected or None in row or any(not row[field] for field in fields):
                raise ValueError(f"{name} has an invalid or duplicate row for ID {key}")
            selected[key] = {field: row[field] for field in selected_fields}
    return selected


def require_rows(table, rows, wanted):
    missing = wanted - rows.keys()
    if missing:
        raise ValueError(f"{table}_JD.txt has no rows for IDs {', '.join(sorted(missing))}")


def backpack_from_tables(directory, selection, *, mount_skins=None):
    """Expand selected IDs and grant binding into a standard backpack profile.

    Args:
        directory: Directory containing the selected item tables.
        selection: Capacity, item bindings and optional discard, strength,
            physical attack ranges, equipment set, refinement, gem socket, chat frame settings and local Paperclip payouts.
        mount_skins: Optional profile for mount appearance definitions.

    Returns:
        The backpack profile with expanded metadata.

    Raises:
        ValueError: The selection, item data, or optional profile is invalid.
    """
    skin_definitions = {} if mount_skins is None else parse_mount_skin_profile(mount_skins)
    optional = {
        "refinement",
        "chat_frame",
        "equipment_set",
        "gem_socket",
        "training_socket",
        "physical_attack_base",
        "auto_sell",
        "paperclip_book_silver",
        "reward_box",
    }
    if not isinstance(selection, dict) or selection.keys() - optional != {"slots", "items"}:
        raise ValueError("A table-backed backpack requires slots and items")
    book_silver = selection.get("paperclip_book_silver")
    if "paperclip_book_silver" in selection and not positive_item_integer(book_silver):
        raise ValueError("Paperclip silver per volume must be a positive integer")
    items = selection["items"]
    if not isinstance(items, dict) or any(
        not isinstance(key, str)
        or not key.isascii()
        or not key.isdecimal()
        or key.startswith("0")
        or not isinstance(entry, dict)
        or entry.keys() - {"strength_bonus", "discardable", "equipment_slot", "physical_attack_bonus", "costume_visual"}
        != {"bound"}
        or type(entry["bound"]) is not bool
        for key, entry in items.items()
    ):
        raise ValueError("Table-backed items require canonical IDs and a bound flag")
    attack_base = (
        parse_physical_attack_range(selection["physical_attack_base"]) if "physical_attack_base" in selection else None
    )

    common_fields = (
        "MaxStackSize",
        "CanUse",
        "MinLevelRequire",
        "MaxLevelRequire",
        "NeedXiuZhenLv",
        "IsSeasonLimit",
        "ProfessionRequire",
        "SexReq",
    )
    optional_fields = ("ClassID", "SubClassID", "ThirdClassID", "BindType", "UniqueEquip", "Color")
    common = read_selected_rows(
        directory,
        "CommonItem",
        common_fields,
        items,
        optional=optional_fields,
        optional_blank=("IsCanBatchUse", "DecomposeId", "FirmBuyType"),
    )
    require_rows("CommonItem", common, items.keys())
    use_fields = ("ScriptId", "IsSkillUse", "ConsumeFlag", "UseParamA", "UseParamB", "CoolDownId")
    uses = read_selected_rows(
        directory,
        "UsableItem",
        use_fields,
        items,
        optional_blank=("UseParamC", "UseParamD", "UseParamE", "UseParamF", "NeatenAutoUseType"),
    )
    restore_fields = {"1": "restore_hp", "2": "restore_mp"}
    posters = {
        key
        for key, use in uses.items()
        if use["ScriptId"] == BOUNTY_SCRIPT
        and use["IsSkillUse"] == "-1"
        and use.get("NeatenAutoUseType") == str(AUTO_USE_BOUNTY)
        and use["UseParamB"] == "-1"
        and use["CoolDownId"] == "-1"
    }
    exp_runes = {
        key: int(use["UseParamA"])
        for key, use in uses.items()
        if use["ScriptId"] == EXP_RUNE_SCRIPT
        and use["IsSkillUse"] == "-1"
        and use.get("NeatenAutoUseType") == str(AUTO_USE_EXP_RUNES)
        and use["CoolDownId"] == "-1"
        and (use["UseParamB"], use.get("UseParamC"), use.get("UseParamD")) == ("0", "1", "1")
        and 3001 <= int(use["UseParamA"]) <= 3006
    }
    study = {
        key
        for key, use in uses.items()
        if int(key) in global_study_bag.MATERIALS
        and use.get("NeatenAutoUseType") == str(global_study_bag.CATEGORY)
        and (use["ScriptId"], use["IsSkillUse"], use["CoolDownId"]) == ("-1", "-1", "-1")
    }
    talisman_shards = {
        key
        for key, use in uses.items()
        if use.get("NeatenAutoUseType") == str(AUTO_USE_TALISMAN_SHARDS)
        and use["ScriptId"] == "-1"
        and use["IsSkillUse"] == "-1"
        and use["CoolDownId"] == "-1"
    }
    box = selection.get("reward_box")
    box_key = None
    if isinstance(box, dict) and box.get("allow_stack") is True:
        box_key = str(box.get("item_id"))
        use = uses.get(box_key, {})
        if (
            use.get("ScriptId") != "270"
            or use.get("IsSkillUse") != "-1"
            or use.get("ConsumeFlag") != "0"
            or use.get("UseParamB") != "1"
            or use.get("CoolDownId") != "-1"
            or int(use["UseParamA"]) <= 0
            or tuple(
                common[box_key][field]
                for field in ("CanUse", "NeedXiuZhenLv", "IsSeasonLimit", "ProfessionRequire", "SexReq")
            )
            != ("1", "-1", "0", "-1", "-1")
        ):
            raise ValueError("Expected an unrestricted selection box with one use per request")
    elif "reward_box" in selection:
        raise ValueError("Table-backed reward boxes require explicit stack support")
    usable = {
        key: use
        for key, use in uses.items()
        if use["ConsumeFlag"] == "1"
        and (use["IsSkillUse"] == "0" or key in posters or key in exp_runes or key in study or key in talisman_shards)
        and (use.get("NeatenAutoUseType") != str(global_study_bag.CATEGORY) or key in study)
        and (
            common[key]["CanUse"],
            common[key]["NeedXiuZhenLv"],
            common[key]["IsSeasonLimit"],
            common[key]["ProfessionRequire"],
            common[key]["SexReq"],
        )
        == ("1", "-1", "0", "-1", "-1")
    }
    frame_key = str(CHAT_FRAME_ITEM) if selection.get("chat_frame") is True else None
    if frame_key is not None:
        unlock = usable.get(frame_key, {})
        if (unlock.get("ScriptId"), unlock.get("UseParamA"), unlock.get("UseParamB"), unlock.get("CoolDownId")) != (
            "352",
            str(UNLOCKED_STYLE),
            str(FRAME_SECONDS),
            "-1",
        ):
            raise ValueError("Invalid chat frame unlock item in the authored backpack selection")
    restorative = {
        key: use for key, use in usable.items() if use["ScriptId"] == "202" and use["UseParamA"] in restore_fields
    }
    ap_potions = {
        key: use for key, use in usable.items() if use["ScriptId"] == AP_POTION_SCRIPT and use["CoolDownId"] == "-1"
    }
    contribution = {
        key: use for key, use in usable.items() if use["ScriptId"] == CONTRIBUTION_SCRIPT and use["CoolDownId"] == "-1"
    }
    currency_items = {
        key: use
        for key, use in usable.items()
        if use["ScriptId"] == CURRENCY_ITEM_SCRIPT
        and use["CoolDownId"] == "-1"
        and use["UseParamA"] in ITEM_WALLET_CURRENCIES
    }
    paperclip = {
        key
        for key, use in usable.items()
        if book_silver
        and use.get("NeatenAutoUseType") == str(AUTO_USE_PAPERCLIP)
        and (use["ScriptId"], use["UseParamB"], use["CoolDownId"]) == ("267", "91018", "-1")
        and 70211 <= int(key) <= 70219
        and use["UseParamA"] == str(22041 + int(key) - 70211)
    }
    credits = {}
    for key, use in usable.items():
        if key in posters:
            credits[key] = BOUNTY_ORDERS
        elif use["CoolDownId"] == "-1" and use["UseParamB"] == "0":
            if use["ScriptId"] == HONOR_SCRIPT:
                credits[key] = HONOR_COIN
            elif use["ScriptId"] == DRAGON_TREASURE_SCRIPT and use.get("NeatenAutoUseType") == str(
                AUTO_USE_DRAGON_TREASURE
            ):
                credits[key] = GED_COIN
    mount_items = {
        key: use
        for key, use in usable.items()
        if skin_definitions
        and (use["ScriptId"], use["CoolDownId"]) == (FASHION_ITEM_SCRIPT, "-1")
        and tuple(use.get(f"UseParam{field}") for field in "EF") == ("0", "0")
        and use.get("UseParamD") in ("0", "1")
        and (common[key].get("ClassID"), common[key].get("SubClassID"), common[key].get("IsCanBatchUse"))
        == ("8", "1", "0")
    }
    cooldown_ids = {row["CoolDownId"] for row in restorative.values()}
    cooldowns = read_selected_rows(directory, "CoolDownTimeInfo", ("CDTime",), cooldown_ids)
    require_rows("CoolDownTimeInfo", cooldowns, cooldown_ids)

    result = {}
    shard_rows = {
        key: row
        for key, row in usable.items()
        if row.get("NeatenAutoUseType") in (str(AUTO_USE_LOW_GRADE_SHARDS), str(AUTO_USE_A_SHARDS))
        and row["ScriptId"] == "292"
        and row["CoolDownId"] == "-1"
    }
    shards = {
        key: row["UseParamA"]
        for key, row in shard_rows.items()
        if row["UseParamB"] == "1" and positive_item_integer(int(row["UseParamA"]))
    }
    universal = {
        key: int(row["UseParamB"])
        for key, row in shard_rows.items()
        if row["NeatenAutoUseType"] == str(AUTO_USE_LOW_GRADE_SHARDS)
        and row["UseParamA"] == "-1"
        and row["UseParamB"] in ("2", "3")
    }
    scrolls = {
        key
        for key, row in usable.items()
        if row["ScriptId"] == "291"
        and row["UseParamA"] in shards.values()
        and row["UseParamB"] == "1"
        and row.get("UseParamC", "0") == "0"
        and row["CoolDownId"] == "-1"
    }
    table_effects = {}
    for key, entry in items.items():
        if "strength_bonus" in entry and not positive_item_integer(entry["strength_bonus"]):
            raise ValueError("An authored weapon strength bonus must be a positive integer")
        row = common[key]
        item = {
            "max_stack": int(row["MaxStackSize"]),
            "bound": entry["bound"],
            "discardable": entry.get("discardable", False),
        }
        result[key] = item
        if "costume_visual" in entry:
            use = uses.get(key, {})
            if (
                entry.keys() - {"bound", "discardable", "costume_visual"}
                or (row.get("ClassID"), row.get("SubClassID"), row["MaxStackSize"]) != ("7", "1", "1")
                or (row["CanUse"], row["NeedXiuZhenLv"], row["IsSeasonLimit"], row["ProfessionRequire"], row["SexReq"])
                != ("1", "-1", "0", "-1", "-1")
                or (use.get("ScriptId"), use.get("IsSkillUse"), use.get("ConsumeFlag"), use.get("CoolDownId"))
                != (FASHION_ITEM_SCRIPT, "-1", "1", "-1")
                or tuple(use.get(f"UseParam{field}") for field in "BCDEF") != ("0", "-1", "0", "0", "0")
            ):
                raise ValueError(f"Unsupported permanent costume item {key}")
            item.update(
                costume=int(use["UseParamA"]),
                costume_visual=entry["costume_visual"],
                min_level=int(row["MinLevelRequire"]),
                max_level=int(row["MaxLevelRequire"]),
            )
        elif key == box_key:
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
        elif key in restorative:
            use = restorative[key]
            cooldown_id = use["CoolDownId"]
            item[restore_fields[use["UseParamA"]]] = int(use["UseParamB"])
            item.update(
                cooldown_id=int(cooldown_id),
                cooldown_ms=int(cooldowns[cooldown_id]["CDTime"]),
                min_level=int(row["MinLevelRequire"]),
                max_level=int(row["MaxLevelRequire"]),
            )
        elif key in ap_potions:
            item.update(
                restore_vigor=int(ap_potions[key]["UseParamA"]),
                min_level=int(row["MinLevelRequire"]),
                max_level=int(row["MaxLevelRequire"]),
            )
        elif key in contribution:
            item.update(
                grant_contribution=int(contribution[key]["UseParamA"]),
                can_batch_use=row.get("IsCanBatchUse") == "1",
                min_level=int(row["MinLevelRequire"]),
                max_level=int(row["MaxLevelRequire"]),
            )
        elif key == frame_key:
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
        elif (
            key in usable
            and usable[key]["CoolDownId"] == "-1"
            and (
                usable[key]["ScriptId"] == SPIRIT_PILL_SCRIPT
                or (
                    usable[key]["ScriptId"] in (REPUTATION_SCRIPT, DIVINITY_PILL_SCRIPT)
                    and usable[key]["UseParamB"] == "0"
                )
            )
        ):
            resource = {
                SPIRIT_PILL_SCRIPT: "skill_soul",
                DIVINITY_PILL_SCRIPT: "divinity",
                REPUTATION_SCRIPT: "reputation",
            }[usable[key]["ScriptId"]]
            amount = int(usable[key]["UseParamA"])
            if not positive_item_integer(amount):
                raise ValueError(f"Invalid {resource} amount")
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
            table_effects[int(key)] = {
                "restore_resource": resource,
                "restore_amount": amount,
                "can_batch_use": row.get("IsCanBatchUse") == "1",
            }
        elif key in usable and (key in study or key in talisman_shards):
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
        elif key in usable and key in exp_runes:
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
            table_effects[int(key)] = {
                "exp_rune_card": exp_runes[key],
                "can_batch_use": row.get("IsCanBatchUse") == "1",
            }
        elif key in shards or key in scrolls or key in universal:
            item.update(min_level=int(row["MinLevelRequire"]), max_level=int(row["MaxLevelRequire"]))
            table_effects[int(key)] = {
                "pneuma_card": None if key in universal else int(usable[key]["UseParamA"]),
                "pneuma_grade": universal.get(key),
                "pneuma_color": int(row["Color"]) if row.get("Color") in ("2", "3", "4") else None,
                "restore_resource": "pneuma_scroll" if key in scrolls else "pneuma_shards",
                "can_batch_use": key not in scrolls and row.get("IsCanBatchUse") == "1",
            }
        elif key in currency_items or key in credits or key in paperclip:
            use = usable[key]
            if key in paperclip:
                currency, amount = SILVER_COIN, book_silver
            elif key in credits:
                currency, amount = credits[key], int(use["UseParamA"])
            else:
                currency, amount = int(use["UseParamA"]), int(use["UseParamB"])
            minimum, maximum = int(row["MinLevelRequire"]), int(row["MaxLevelRequire"])
            if not positive_item_integer(amount) or not positive_item_integer(maximum) or not 0 <= minimum <= maximum:
                raise ValueError("Invalid currency item amount or level limits")
            table_effects[int(key)] = {
                "wallet_credit": (currency, amount),
                "min_level": minimum,
                "max_level": maximum,
                "can_batch_use": row.get("IsCanBatchUse") == "1",
            }
        elif key in mount_items:
            use = mount_items[key]
            fashion_id, color_index = int(use["UseParamA"]), int(use["UseParamB"])
            definition = skin_definitions.get(fashion_id)
            auto_mount = use["UseParamD"] == "1"
            duration = use.get("UseParamC", "")
            seconds = 0
            if duration != "-1":
                if (
                    auto_mount
                    or definition is None
                    or not definition.mount_id
                    or not duration.isdecimal()
                    or len(duration) > 8
                    or not 0 < int(duration) <= MAX_ITEM_INTEGER // 60
                ):
                    continue
                seconds = int(duration) * 60
            if (
                definition is not None
                and 0 <= color_index < len(definition.colors)
                and definition.colors[color_index] >= 0
                and (not auto_mount or definition.mount_id)
            ):
                minimum, maximum = int(row["MinLevelRequire"]), int(row["MaxLevelRequire"])
                if not positive_item_integer(maximum) or not 0 <= minimum <= maximum:
                    raise ValueError("Invalid mount skin level limits")
                color_charm = definition.color_charm_values[color_index] if definition.color_charm_values else 0
                color_count = FASHION_COLOR_SLOTS if auto_mount else len(definition.colors)
                table_effects[int(key)] = {
                    "mount_skin": MountSkin(
                        fashion_id,
                        color_index,
                        definition.colors[color_index],
                        color_count,
                        definition.mount_id if auto_mount else 0,
                        definition.charm_value + color_charm,
                    ),
                    "mount_skin_duration_seconds": seconds,
                    "min_level": minimum,
                    "max_level": maximum,
                }
    profile = parse_bag(
        {
            key: value
            for key, value in selection.items()
            if key not in {"equipment_set", "physical_attack_base", "paperclip_book_silver"}
        }
        | {"items": result}
    )
    for key, use in usable.items():
        if "NeatenAutoUseType" in use:
            table_effects.setdefault(int(key), {})["auto_use_category"] = int(use["NeatenAutoUseType"] or -1)
    for key, row in common.items():
        if (number := row.get("DecomposeId")) and number.isascii() and number.isdecimal() and int(number) > 0:
            table_effects.setdefault(int(key), {})["decompose_id"] = int(number)
    pickup_binding = {"0": False, "1": True}
    bound_items = {
        item_id: replace(
            item,
            pickup_bound=pickup_binding.get(common[str(item_id)].get("BindType")),
            firm_buy_type=common[str(item_id)].get("FirmBuyType"),
            **table_effects.get(item_id, {}),
        )
        for item_id, item in profile.items.items()
    }
    equipment = {}
    for key, row in common.items():
        subclass = row.get("SubClassID")
        authored_slot = "equipment_slot" in items[key]
        starplate_slot = subclass == "10" and items[key].get("equipment_slot") == STARPLATE_SLOT
        if subclass != "1" and not (subclass in {"2", "3"} and authored_slot) and not starplate_slot:
            continue
        if (
            row.get("ClassID"),
            row["MaxStackSize"],
            row.get("UniqueEquip"),
            row["NeedXiuZhenLv"],
            row["IsSeasonLimit"],
            row["SexReq"],
        ) != ("1", "1", "0", "-1", "0", "-1"):
            continue
        bind_type = row.get("BindType")
        ring_slot = (
            subclass == "3" and row.get("ThirdClassID") == "1" and items[key].get("equipment_slot") in RING_SLOTS
        )
        prebound_equipment = (starplate_slot or ring_slot) and bind_type == "2" and items[key]["bound"]
        if bind_type not in pickup_binding and not prebound_equipment:
            continue
        minimum = int(row["MinLevelRequire"])
        maximum = int(row["MaxLevelRequire"])
        profession = int(row["ProfessionRequire"])
        slot = items[key].get("equipment_slot", WEAPON_SLOT)
        if type(slot) is not int or not 0 <= slot <= MAX_EQUIPMENT_SLOT:
            raise ValueError("An authored equipment slot is out of range")
        if 0 <= minimum <= maximum and profession >= -1:
            equipment[int(key)] = EquipmentRule(
                slot, minimum, maximum, profession, strength_bonus=items[key].get("strength_bonus", 0)
            )
    for key, entry in items.items():
        rule = equipment.get(int(key))
        if "equipment_slot" in entry and rule is None:
            raise ValueError("An authored equipment slot requires a supported item")
        if "strength_bonus" in entry and (rule is None or rule.slot != WEAPON_SLOT):
            raise ValueError("An authored strength bonus requires a supported weapon")
        if "physical_attack_bonus" in entry:
            if attack_base is None or rule is None or rule.slot != WEAPON_SLOT:
                raise ValueError("An authored physical attack bonus requires a base range and a supported weapon")
            bonus = parse_physical_attack_range(entry["physical_attack_bonus"])
            if attack_base[1] + bonus[1] > MAX_ITEM_INTEGER:
                raise ValueError("The resulting physical attack range is out of bounds")
            equipment[int(key)] = replace(rule, physical_attack_bonus=bonus)
    if equipment and (directory / "EquipAttr_JD.txt").is_file():
        visuals = read_selected_rows(directory, "EquipAttr", ("VisualId",), {str(item) for item in equipment})
        for key, row in visuals.items():
            visual_id = int(row["VisualId"])
            if visual_id in (-1, 0):
                continue
            if not positive_item_integer(visual_id):
                raise ValueError(f"Invalid visual ID for EquipAttr item {key}")
            item_id = int(key)
            equipment[item_id] = replace(equipment[item_id], visual_id=visual_id)
    mount_ids = {fashion_id: skin.mount_id for fashion_id, skin in skin_definitions.items() if skin.mount_id}
    equipment_set = parse_equipment_set(selection["equipment_set"], equipment) if "equipment_set" in selection else None
    return replace(
        profile,
        items=bound_items,
        equipment=equipment,
        mount_skins_enabled=bool(skin_definitions),
        mount_ids_by_fashion=mount_ids,
        equipment_set=equipment_set,
        physical_attack_base=attack_base,
    )


def parse_physical_attack_range(values):
    """Validate the authored minimum and maximum physical attack values.

    Args:
        values: JSON pair of nonnegative integers in ascending order.

    Returns:
        Validated minimum and maximum.

    Raises:
        ValueError: The pair is invalid or outside the supported stat range.
    """
    if (
        not isinstance(values, list)
        or len(values) != 2
        or any(type(value) is not int for value in values)
        or not 0 <= values[0] <= values[1] <= MAX_ITEM_INTEGER
    ):
        raise ValueError("Invalid physical attack range")
    return values[0], values[1]


def parse_equipment_set(config, equipment):
    """Validate one authored set against the supported equipment slots.

    Args:
        config: Member IDs, piece count and the authored strength or physical-critical rate bonus.
        equipment: Equipment rules for the selected item IDs.

    Returns:
        The set rule with canonical member IDs.

    Raises:
        ValueError: The rule is invalid or too few member slots can be worn together.
    """
    required = {"item_ids", "pieces"}
    bonuses = {"strength_bonus", "physical_critical_rate_bonus_bp"}
    if (
        not isinstance(config, dict)
        or not required <= config.keys() <= required | bonuses
        or not bonuses & config.keys()
    ):
        raise ValueError("An authored equipment set requires member IDs, a threshold and a stat bonus")
    item_ids, pieces = config["item_ids"], config["pieces"]
    strength = config.get("strength_bonus", 0)
    crit_rate = config.get("physical_critical_rate_bonus_bp", 0)
    if (
        not isinstance(item_ids, list)
        or any(not positive_item_integer(item) or item not in equipment for item in item_ids)
        or len(set(item_ids)) != len(item_ids)
        or type(pieces) is not int
        or not 2 <= pieces <= len({equipment[item].slot for item in item_ids})
        or ("strength_bonus" in config and not positive_item_integer(strength))
        or (
            "physical_critical_rate_bonus_bp" in config and (type(crit_rate) is not int or not 1 <= crit_rate <= 10_000)
        )
    ):
        raise ValueError("Invalid authored equipment set members, threshold or stat bonus")
    return EquipmentSetRule(frozenset(item_ids), pieces, strength, crit_rate)
