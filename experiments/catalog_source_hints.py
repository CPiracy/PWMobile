"""Classify acquisition evidence for every item in the local Global JD catalog."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

from catalog_craft_references import craft_references
from catalog_decomposition_references import xinfa_resolve_references
from catalog_progression_references import PROGRESSION_TABLES, progression_references
from inspect_dungeon_catalog import read_table
from probe_resources import BUNDLE_PATH, cache_table, sha256
from quest_dependencies import analyze
from pwm.game.global_inventory import positive_item_integer
from quest_loot_hints import hints

SHOP_TABLES = {
    "ExchangeShop": ("TabIndex", "Cost", "ReqLevel", "FuncOpenLevel", "SellStart", "SellEnd",
                     "LimitCount", "RefreshType", "Season", "SeasonType"),
    "TokenExchangeShop": ("ShopVersion", "Price", "Stack", "LevelReq", "SellStart", "SellEnd",
                          "IsSell", "LimitCount", "SeasonType"),
    "ActivenessShop": ("AwardIndex", "ItemNum", "NeedActiveness", "MinLevel", "MaxLevel",
                       "ExAwardStartTime", "ExAwardEndTime"),
    "YuanBaoShop": ("TabIndex", "Stack", "Price", "CurrencyType", "SellStart", "SellEnd",
                   "IsSell", "ServerLv", "SeasonType"),
}
TOKEN_VERSION_COLUMNS = ("StartTime", "EndTime", "PlayerLevelLimit", "TokenItemId", "TokenMaxCount",
                         "CoinCostCurrencyType", "CoinPrice", "MaxBuyCount")
BUNDLE_TABLES = ("MisBonus", "MisLimit", "MisLootItem", "StaticSystemshop", "ItemSource", "ItemSourceLogic",
                 "CompoundFormula", "ChooseRewardItemBox", "CraftsmanForgeFormula", "LifeSkillMaking",
                 "XinFaBase", "XinFaXinDeResolve", *PROGRESSION_TABLES)
AUDIT_STATUSES = ("reachable", "missing", "excluded", "unreviewed")


def read_catalog(stream):
    """Read the fields needed for source classification without retaining table assets.

    Args:
        stream: Open CommonItem TSV, with integer and comment metadata rows.

    Returns:
        Item names, classes, annotations and source group IDs indexed by item ID.

    Raises:
        ValueError: A catalog ID or required column is invalid.
    """
    rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
    fields = rows.fieldnames or ()
    if len(set(fields)) != len(fields) or not {"Id", "Name", "ClassID", "SubClassID", "SourceId", "Desc"} <= set(fields):
        raise ValueError("Invalid CommonItem columns")
    items = {}
    for row in rows:
        key = row["Id"]
        if key == "INT" or key.startswith("#"):
            continue
        if not key.isascii() or not key.isdecimal() or int(key) in items:
            raise ValueError(f"Invalid or duplicate CommonItem ID {key}")
        items[int(key)] = {
            "name": row["Name"], "class_id": int(row["ClassID"]),
            "subclass_id": int(row["SubClassID"]), "source_id": int(row["SourceId"] or -1),
            "annotation": row["Desc"], "min_level": int(row.get("MinLevelRequire") or -1),
        }
    if not items:
        raise ValueError("Empty CommonItem catalog")
    return items


def _direct_references(tables):
    """Index structured quest and shop item references without assuming access.

    Args:
        tables: Decoded JD tables by name and row ID.

    Returns:
        A list of references by output item ID and a count of unresolved reward rows.
    """
    references = defaultdict(list)
    issues = Counter()
    for quest, row in sorted(tables["MisBase"].items()):
        bonus_id = int(row["BonusID"])
        bonus = tables["MisBonus"].get(bonus_id)
        if not bonus:
            if bonus_id > 0:
                issues["missing_bonus"] += 1
            continue
        limit_id = int(row.get("LimitID", -1))
        limit = tables.get("MisLimit", {}).get(limit_id)
        mission = {}
        if limit is not None:
            mission["conditions"] = {
                name: [item for item in value if item > 0] if isinstance(value, list) else value
                for name, value in limit.items() if name != "m_Id"
            }
        elif limit_id > 0:
            issues["missing_limit"] += 1
        for field in ("m_ChoosedID", "m_GoldIssueRandomId"):
            if bonus.get(field, -1) > 0:
                issues[field] += 1
        for kind, id_key, qty_key in (("reward", "m_ItemID", "m_ItemNum"), ("tool", "m_ToolID", "m_ToolNum"),
                                      ("profession", "m_ProItemID", "m_ProNum")):
            for index, (item, quantity) in enumerate(zip(bonus.get(id_key, ()), bonus.get(qty_key, ()), strict=True)):
                if (item > 0) != (quantity > 0):
                    issues["invalid_reward_pairs"] += 1
                elif item > 0:
                    candidate = {"kind": "quest_reward", "quest_id": quest, "bonus_id": bonus_id,
                                 "reward_type": kind, "quantity": quantity, **mission}
                    if kind == "profession":
                        candidate["profession_index"] = index
                    references[item].append(candidate)
    for shop, row in sorted(tables["StaticSystemshop"].items()):
        for slot, (item, currency, price, level) in enumerate(zip(
            row["m_Pid"], row["m_MoneyType"], row["m_Price"], row["m_Level"], strict=True
        )):
            if item > 0:
                references[item].append({"kind": "static_shop", "shop_id": shop, "slot": slot,
                                         "open_flag": row["m_IsOpen"], "currency": currency,
                                         "price": price, "min_level": level})
    versions = defaultdict(list)
    for key, row in sorted(tables.get("TokenExchangeShopVersion", {}).items()):
        versions[row["ShopVersion"]].append({
            "row_id": key, **{column: row[column] for column in TOKEN_VERSION_COLUMNS if column in row}
        })
    for table, columns in SHOP_TABLES.items():
        for key, row in sorted(tables.get(table, {}).items()):
            item = int(row["ItemId"])
            if item > 0:
                candidate = {"kind": table, "offer_id": key,
                             **{column: row[column] for column in columns if column in row}}
                if table == "TokenExchangeShop":
                    candidate["versions"] = versions.get(row["ShopVersion"], [])
                references[item].append(candidate)
    return references, dict(sorted(issues.items()))


def _combine_references(formulas, items):
    """Keep well-formed CompoundFormula links without evaluating material acquisition."""
    references, issues = defaultdict(list), defaultdict(list)
    counts = Counter()
    for key, row in sorted(formulas.items()):
        product = row["m_ProductId"]
        if not positive_item_integer(product):
            issues["invalid_product"].append(key)
            continue
        if len(row["m_Stuff"]) != len(row["m_StuffCount"]):
            issues["misaligned_ingredients"].append(key)
            continue
        materials = [(item, amount) for item, amount in zip(row["m_Stuff"], row["m_StuffCount"], strict=True)
                     if (item, amount) != (-1, -1)]
        if not materials or not all(positive_item_integer(item) and positive_item_integer(amount)
                                    for item, amount in materials):
            issues["invalid_ingredient_pair"].append(key)
            continue
        if any(item == product for item, _ in materials):
            issues["self_ingredient"].append(key)
            continue
        if any(item not in items for item, _ in materials):
            issues["unknown_ingredient"].append(key)
            continue
        references[product].append({
            "kind": "combine",
            "formula_id": key,
            "materials": [{"item_id": item, "quantity": amount} for item, amount in materials],
            "conditions": {field: row[field] for field in ("m_ShowPriority", "m_AnyStuffShow",
                                                            "m_InheritStallTime", "m_NeedBindNotice")},
        })
        counts["single_material" if len(materials) == 1 else "multiple_materials"] += 1
    return references, counts, issues


def _choice_references(items, uses, choices):
    """Index explicit single-choice box links without granting their contents.

    Args:
        items: Known item IDs in the catalog.
        uses: Cached UsableItem rows keyed by parent item.
        choices: ChooseRewardItemBox definitions keyed by selection ID.

    Returns:
        Links by child ID and diagnostics for unsupported or incomplete rows.
    """
    links = defaultdict(list)
    missing, unsupported = set(), []
    errors = Counter()
    fields = ("ItemID", "ItemNum", "LowerLevelLimit", "UpperLevelLimit", "NeedSeason", "ServerOpenDay")
    for parent, use in sorted(uses.items()):
        if use["ScriptId"] != "270" or parent not in items:
            continue
        if use["UseParamB"] != "1" or not use["UseParamA"].isdecimal():
            unsupported.append(parent)
            continue
        choice = int(use["UseParamA"])
        if choice not in choices:
            missing.add(choice)
            continue
        columns = [choices[choice]["m_" + field] for field in fields]
        for index, (child, quantity, low, high, season, day) in enumerate(zip(*columns, strict=True)):
            if (child, quantity) == (-1, -1):
                continue
            if child not in items or not positive_item_integer(quantity) or child == parent:
                errors[choice] += 1
                continue
            links[child].append({"kind": "choice_box", "box_id": parent, "choice_id": choice,
                                 "index": index, "quantity": quantity, "lower_level": low,
                                 "upper_level": high, "season": season, "server_open_day": day})
    return links, {"missing_choices": sorted(missing), "unsupported_boxes": unsupported,
                   "invalid_links_by_choice": dict(errors)}


def _catalog_groups(groups, logic):
    """Resolve source groups through their own IDs before looking up logic rows.

    Args:
        groups: ItemSource rows keyed by source group ID.
        logic: ItemSourceLogic rows keyed by logic table row ID.

    Returns:
        Group diagnostics, including listings that cannot be joined to logic.
    """
    result = {}
    for key, row in groups.items():
        advertised = {value for value in (*row["m_Source"], *row["m_LimitSource"]) if value > 0}
        resolved = advertised & logic.keys()
        missing = advertised - resolved
        if resolved:
            state = "partial" if missing else "resolved"
        else:
            state = "missing_logic" if missing else "no_logic"
        result[key] = {"id": key, "state": state, "logic_ids": sorted(resolved), "missing_logic_ids": sorted(missing)}
        if {"m_StartTime", "m_EndTime"} <= row.keys():
            limited = [{"logic_id": value, "start": start, "end": end}
                       for value, start, end in zip(row["m_LimitSource"], row["m_StartTime"], row["m_EndTime"], strict=True)
                       if value > 0]
            if limited:
                result[key]["limited"] = limited
    return result


def _quest_hints(items, tables):
    """Attach text and annotation leads while preserving ambiguity.

    Args:
        items: Catalog entries keyed by item ID.
        tables: Decoded JD tables.

    Returns:
        Candidate quest objectives by item ID and the objective diagnostics.
    """
    names, annotations = defaultdict(list), defaultdict(list)
    for key, row in items.items():
        if row["class_id"] == 6 and (name := row["name"].strip().casefold()):
            names[name].append(key)
            if note := row.get("annotation"):
                annotations[note].append(key)
    by_item = defaultdict(list)
    objectives = list(hints(tables["MisBase"], tables["MisDictionary"], tables["MisLootItem"], names, annotations))
    for row in objectives:
        text = set(row["candidates"])
        annotated = set(row["note_candidates"])
        for key in text | annotated:
            by_item[key].append({"kind": "quest_objective", "quest_id": row["quest"], "objective": row["objective"],
                                 "npc_id": row["npc"], "count": row["count"], "target": row["target"],
                                 "candidate_count": len(text | annotated),
                                 "match": row["evidence"] if key in text else "annotation"})
    return by_item, objectives


def classify(items, tables):
    """Classify every catalog ID before a game profile is available.

    Args:
        items: The full local item catalog as returned by read_catalog.
        tables: Saved JD tables used for static source references and leads.

    Returns:
        A complete ordered catalog, diagnostics and counts by evidence class.
    """
    references, issues = _direct_references(tables)
    combine, formula_counts, formula_issues = _combine_references(tables.get("CompoundFormula", {}), items)
    combine_prior_status, combine_overlaps = Counter(), Counter()
    boxes, box_summary = _choice_references(items, tables.get("UsableItem", {}), tables.get("ChooseRewardItemBox", {}))
    box_prior = Counter()
    craft, craft_summary = craft_references(items, tables)
    resolve = xinfa_resolve_references(items, tables.get("XinFaBase", {}), tables.get("XinFaXinDeResolve", {}))
    progression = progression_references(items, tables)
    quest_hints, objectives = _quest_hints(items, tables)
    groups = _catalog_groups(tables["ItemSource"], tables["ItemSourceLogic"])
    counts, group_counts, by_kind = Counter(), Counter(), Counter()
    rows, outside, by_class = [], defaultdict(set), defaultdict(Counter)
    for item, metadata in sorted(items.items()):
        group_id = metadata["source_id"]
        group = groups.get(group_id)
        if group is None and group_id > 0:
            group = {"id": group_id, "state": "missing_group", "logic_ids": [], "missing_logic_ids": []}
        group_counts[group["state"] if group else "no_group"] += 1
        leads = quest_hints.get(item, [])
        direct = references.get(item, [])
        has_hint = bool(leads or group and group["logic_ids"])
        status = "referenced" if direct else "hint_only" if has_hint else "unresolved"
        if recipes := combine.get(item):
            combine_prior_status[status] += 1
            combine_overlaps.update({reference["kind"] for reference in direct})
            direct = [*direct, *recipes]
            status = "referenced"
        if options := boxes.get(item):
            box_prior[status] += 1
            direct = [*direct, *options]
            status = "referenced"
        if outputs := progression.get(item):
            direct = [*direct, *outputs]
            status = "referenced"
        if outputs := resolve.get(item):
            direct = [*direct, *outputs]
            status = "referenced"
        if item in craft:
            leads, direct = list(leads), list(direct)
        for link in craft.get(item, ()):
            if link["kind"] == "forge_preview":
                leads.append(link)
                if status == "unresolved":
                    status = "hint_only"
            else:
                direct.append(link)
                status = "referenced"
        counts[status] += 1
        by_class[metadata["class_id"]][status] += 1
        kinds = {row["kind"] for row in (*direct, *leads)}
        if group and group["logic_ids"]:
            kinds.add("item_source")
        by_kind.update(kinds)
        row = {key: metadata[key] for key in ("name", "class_id", "subclass_id")}
        row.update(item_id=item, status=status, references=direct, hints=leads)
        if "min_level" in metadata:
            row["min_level"] = metadata["min_level"]
        if group is not None:
            row["source_group"] = group
        if status == "unresolved":
            row["reason"] = group["state"] if group else "no_reference_in_checked_tables"
        rows.append(row)
    for sources in (references, combine):
        for item in sources.keys() - items.keys():
            for ref in sources[item]:
                outside[ref["kind"]].add(item)
    return {
        "summary": {
            "counts": dict(counts), "group_counts": dict(group_counts), "items_by_kind": dict(by_kind),
            "counts_by_class": {str(key): dict(counter) for key, counter in sorted(by_class.items())},
            "outside_catalog": {kind: sorted(ids) for kind, ids in sorted(outside.items())},
            "craft": craft_summary,
            "choice_boxes": box_summary | {"rewards_by_prior_status": dict(box_prior)},
            "combine": {
                "formulas": dict(formula_counts),
                "issues": dict(formula_issues),
                "products_with_other_references": dict(combine_overlaps),
                "products_by_prior_status": dict(combine_prior_status),
            },
            "quest_reward_issues": issues, "quest_objective_count": len(objectives),
            "quest_objectives_without_candidates": sum(
                not row["candidates"] and not row["note_candidates"] for row in objectives
            ),
        },
        "source_logic": {key: {"logic_id": row["m_LogicId"], "title": row.get("m_Title", "")}
                         for key, row in sorted(tables["ItemSourceLogic"].items())},
        "items": rows,
    }


def apply_profile_audits(report, profiles):
    """Attach audited acquisition paths without changing the table evidence."""
    indexed = {row["item_id"]: row for row in report["items"]}
    by_item, reserve = defaultdict(list), defaultdict(list)
    for label, audit in sorted(profiles.items()):
        seen = set()
        if not label.strip() or not isinstance(audit, list):
            raise ValueError(f"Invalid audit profile {label!r}")
        for row in audit:
            if not isinstance(row, dict):
                raise ValueError(f"Invalid audit row in {label}")
            item, status, reason = row.get("item_id"), row.get("status"), row.get("reason")
            if (type(item) is not int or item not in indexed or item in seen or status not in AUDIT_STATUSES
                    or not isinstance(reason, str) or not reason.strip()):
                raise ValueError(f"Invalid or duplicate audit row for {item!r} in {label}")
            seen.add(item)
            if status != "unreviewed":
                source = row.get("source_type", "ordinary")
                if source not in ("ordinary", "reserve"):
                    raise ValueError(f"Unknown acquisition route {source!r}")
                grouped = reserve if source == "reserve" else by_item
                grouped[item].append({"profile": label, "status": status, "reason": reason})
    counts = Counter(dict.fromkeys(AUDIT_STATUSES, 0))
    by_evidence = defaultdict(Counter)
    reserve_only = 0
    for item, row in indexed.items():
        details = by_item.get(item, [])
        statuses = {detail["status"] for detail in details}
        status = next((state for state in AUDIT_STATUSES if state in statuses), "unreviewed")
        counts[status] += 1
        by_evidence[status][row["status"]] += 1
        row["availability"] = {"status": status}
        if details:
            row["availability"]["profiles"] = details
        if item in reserve:
            row["reserve"] = reserve[item]
            if status in ("missing", "unreviewed") and any(r["status"] == "reachable" for r in reserve[item]):
                reserve_only += 1
    report["summary"].update(availability_counts=dict(counts), availability_by_evidence=dict(by_evidence),
                             reserve_only=reserve_only)


ADMISSION_FIELDS = {
    "any_of": "m_PreMisIDOr",
    "all_of": "m_PreMisIDAnd",
    "excluded_missions": "m_PreMisIDNot",
}


def _quest_prerequisites(limit):
    """Group the positive mission restrictions by admission condition.

    Args:
        limit: Decoded mission admission fields.

    Returns:
        Required, alternative and excluded mission IDs as separate sets.
    """
    return {name: {quest for quest in limit.get(field, ()) if quest > 0}
            for name, field in ADMISSION_FIELDS.items()}


def _quest_blockers(limit, prerequisites, level, profession, race, completed, started):
    """Identify the admission conditions unsatisfied at a checkpoint.

    Args:
        limit: Decoded mission admission fields.
        prerequisites: Grouped positive mission requirements.
        level: Current character level.
        profession: Current profession ID.
        race: Current race ID.
        completed: IDs of completed missions.
        started: IDs of active or completed missions.

    Returns:
        Unmet requirements and conditions needing further verification.
    """
    blockers = {}
    for name, field, current in (("level", "m_LowLevel", level), ("profession", "m_ProfessionID", profession),
                                 ("race", "m_RaceID", race)):
        required = limit.get(field, -1)
        if (required > current if name == "level" else required >= 0 and required != current):
            blockers[name] = required
    for name, quests in prerequisites.items():
        if name == "excluded_missions":
            unmet = quests & started
        elif name == "any_of" and quests & completed:
            unmet = set()
        else:
            unmet = quests - completed
        if unmet:
            blockers[name] = sorted(unmet)
    other = {field: limit[field] for field in ("m_LowXiuZhenLevel", "m_ServerStartTime", "m_SeasonLimit",
                                               "m_UnlockNewFunId", "m_Camp", "m_RechargeCase")
             if limit.get(field, -1) != -1}
    if other:
        blockers["unverified_conditions"] = other
    return blockers


def quest_graph(tables, checkpoint):
    """Report structural admission routes with the source of each rule.

    Args:
        tables: Decoded mission and limit tables.
        checkpoint: Character attributes, observed state and optional explain_mission target.

    Returns:
        Status, immediate dependencies and gate evidence by mission ID.

    Raises:
        ValueError: The checkpoint or an admission rule is malformed.
    """
    missions = tables["MisBase"]
    level, profession, race, completed, started = _checkpoint(missions, checkpoint)
    rules, evidence = {}, {}
    incoming = defaultdict(dict)
    exclusions = defaultdict(list)
    unlocks = defaultdict(list)
    active = started - completed
    blocked, uncertain = set(), set()
    for quest, row in sorted(missions.items()):
        limit_id = int(row.get("LimitID") or -1)
        limit = tables["MisLimit"].get(limit_id)
        groups = _quest_prerequisites(limit or {})
        blockers = _quest_blockers(limit or {}, groups, level, profession, race, completed, started)
        if limit is None:
            blockers["missing_limit"] = limit_id
        if blockers.keys() & {"level", "race", "profession"}:
            blocked.add(quest)
        if "unverified_conditions" in blockers:
            uncertain.add(quest)
        rules[quest] = groups if limit is not None else None
        for excluded in groups["excluded_missions"]:
            exclusions[excluded].append(quest)
        if quest not in started and blockers and blockers.keys() <= {"all_of", "any_of"}:
            for prior in active.intersection(groups["all_of"] | groups["any_of"]):
                if not _quest_blockers(limit, groups, level, profession, race, completed | {prior}, started):
                    unlocks[prior].append(quest)
        successors = {}
        for column, value in sorted(row.items()):
            if re.fullmatch(r"Next\w*MisID\d+", column) and int(value) > 0:
                target = int(value)
                successors[column] = target
                incoming[target].setdefault(quest, []).append(column)
        evidence[quest] = {
            "admission_sources": {key: ADMISSION_FIELDS[key] for key, ids in groups.items() if ids},
            "successors": successors,
            "missing_successors": sorted(set(successors.values()) - missions.keys()),
            "acceptance": {key: int(row[key]) for key in ("AutoAccept", "AutoAcceptTrigerType") if key in row},
            "limit_id": limit_id,
            "prerequisites": {key: sorted(ids) for key, ids in groups.items()},
            "missing_references": sorted(set().union(*groups.values()) - missions.keys()),
            "blockers": blockers,
        }
    routes = analyze(rules, completed, started, blocked=blocked, uncertain=uncertain,
                     explain=checkpoint.get("explain_mission"))
    for quest, fields in evidence.items():
        fields.update(routes[quest], predecessors=incoming.get(quest, {}),
                      excluded_by=exclusions.get(quest, []), unlocks_on_turn_in=unlocks.get(quest, []))
    return evidence


def _checkpoint(missions, checkpoint):
    """Validate mission state and extract the role's admission attributes.

    Args:
        missions: Known mission records indexed by ID.
        checkpoint: Character attributes and mission state.

    Returns:
        Level, profession, race, completed IDs and all started IDs.

    Raises:
        ValueError: The checkpoint has invalid attributes or mission state.
    """
    level, profession, race = (checkpoint.get(name) for name in ("level", "profession", "race"))
    completed = checkpoint.get("completed_missions")
    active = checkpoint.get("active_missions", [])
    if (any(type(value) is not int for value in (level, profession, race)) or level < 1 or min(profession, race) < 0
            or any(not isinstance(quests, list) or any(type(quest) is not int or quest not in missions
                                                       for quest in quests) for quests in (completed, active))
            or set(completed) & set(active)):
        raise ValueError("Invalid quest checkpoint")
    completed = set(completed)
    started = completed | set(active)
    return level, profession, race, completed, started


def quest_frontier(tables, checkpoint):
    """Find quests linked to completed predecessors and report admission gates.

    Include complete prerequisite groups even when their conditions are met at
    this checkpoint so alternatives remain distinct from required missions.

    Args:
        tables: Decoded mission, limit and reward tables.
        checkpoint: Character attributes and observed active and completed missions.

    Returns:
        Mission reports with linked predecessors, prerequisite groups and blockers.

    Raises:
        ValueError: The checkpoint has invalid attributes or mission state.
    """
    missions = tables["MisBase"]
    level, profession, race, completed, started = _checkpoint(missions, checkpoint)
    result = []
    for quest, row in sorted(missions.items()):
        limit = tables["MisLimit"].get(int(row.get("LimitID") or -1), {})
        prerequisites = _quest_prerequisites(limit)
        linked = completed & (prerequisites["any_of"] | prerequisites["all_of"])
        if quest in started or not linked:
            continue
        blockers = _quest_blockers(limit, prerequisites, level, profession, race, completed, started)
        bonus_id = int(row.get("BonusID") or -1)
        bonus = tables["MisBonus"].get(bonus_id, {})
        dictionary = tables.get("MisDictionary", {}).get(quest, {})
        result.append({
            "quest_id": quest,
            "name": dictionary.get("Name", ""),
            "state": "blocked_at_checkpoint" if blockers else "needs_route_proof",
            "linked_predecessors": sorted(linked),
            "prerequisites": {name: sorted(quests) for name, quests in prerequisites.items()},
            "blockers": blockers,
            "logic_type": int(row.get("LogicType") or -1),
            "logic_ids": [int(row[field]) for field in ("LogicID0", "LogicID1", "LogicID2")
                          if int(row.get(field) or -1) > 0],
            "script_id": int(row.get("ScriptID") or -1),
            "event_trigger_id": int(row.get("EventTriggerID") or -1),
            "placements": {field: int(value) for field, value in dictionary.items()
                           if field.startswith(("AceptNpc", "ComitNpc", "TarNpc")) and int(value or -1) > 0},
            "bonus_id": bonus_id,
            "silver": bonus.get("m_Money", 0),
        })
    return result


def main():
    """Write a reproducible classification from local Global JD inputs."""
    import UnityPy

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True, help="Global AppGallery APK")
    parser.add_argument("--schema", type=Path, required=True, help="Matching IL2CPP dump.cs")
    parser.add_argument("--tables", type=Path, required=True, help="Saved ResData/EN/Table directory")
    parser.add_argument("--output", type=Path, required=True, help="New local JSON report")
    parser.add_argument("--audit-report", action="append", nargs=2, metavar=("LABEL", "PATH"), default=[],
                        help="Named audit_loot report from a verified game profile")
    parser.add_argument("--quest-checkpoint", type=Path, help="Observed profession, race, level and mission states")
    parser.add_argument("--require-coverage", action="store_true",
                        help="Return 1 after writing the report if any catalog item is missing or unreviewed")
    parser.add_argument("--allow-reserve", action="store_true",
                        help="Accept verified reserve purchases for coverage without changing ordinary counts")
    args = parser.parse_args()
    if args.allow_reserve and not args.require_coverage:
        parser.error("--allow-reserve requires --require-coverage")
    if args.require_coverage and not args.audit_report:
        parser.error("--require-coverage requires at least one --audit-report")
    with ZipFile(args.apk) as apk:
        payload = apk.read(BUNDLE_PATH)
    archive = UnityPy.load(payload)
    schema = args.schema.read_bytes()
    decoded_schema = schema.decode("utf-8-sig")
    tables = {name: read_table(archive, decoded_schema, name, "JD")[0] for name in BUNDLE_TABLES}
    catalog = args.tables / "CommonItem_JD.txt"
    with catalog.open(encoding="utf-8-sig", newline="") as stream:
        items = read_catalog(stream)
    inputs = {catalog.name: sha256(catalog.read_bytes()), "bundle": sha256(payload), "schema": sha256(schema)}
    for name in ("MisBase", "MisDictionary", "UsableItem", "TokenExchangeShopVersion", *SHOP_TABLES):
        path = args.tables / f"{name}_JD.txt"
        tables[name], _, metadata = cache_table(path)
        inputs[path.name] = metadata["sha256"]
    report = classify(items, tables)
    if args.audit_report:
        audits = {}
        for label, path in args.audit_report:
            if label in audits:
                parser.error(f"Duplicate audit label {label!r}")
            payload = Path(path).read_bytes()
            audits[label] = json.loads(payload)
            inputs.setdefault("profile_audits", {})[label] = sha256(payload)
        apply_profile_audits(report, audits)
    if args.quest_checkpoint:
        payload = args.quest_checkpoint.read_bytes()
        checkpoint = json.loads(payload)
        report["quest_frontier"] = {"checkpoint": checkpoint, "quests": quest_frontier(tables, checkpoint)}
        report["quest_graph"] = quest_graph(tables, checkpoint)
        inputs["quest_checkpoint"] = sha256(payload)
    report["inputs_sha256"] = inputs
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(report, output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        output.write("\n")
    if args.require_coverage:
        counts = report["summary"]["availability_counts"]
        print(" ".join(f"{key}={counts[key]}" for key in AUDIT_STATUSES))
        print("reserve_only=", report["summary"]["reserve_only"], sep="")
        gaps = counts["missing"] + counts["unreviewed"]
        if args.allow_reserve:
            gaps -= report["summary"]["reserve_only"]
        print(f"uncovered={gaps}")
        return int(gaps > 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
