"""Compare mission references and summarize offline admission and reward evidence."""

import argparse
import json
import sys
import tomllib
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from build_global_quest_reward_profile import fixed_rewards
from inspect_dungeon_catalog import read_table, table_fields
from quest_batch_report import read_package

from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_links,
)

TABLES = ("MisBase", "MisLimit", "MisBonus")


def compare_base(embedded, mounted, branches):
    """Compare indexed references without compacting empty slots.

    Args:
        embedded: Numeric source row from the local offline comparison.
        mounted: Localized numeric fields from the active CDN.
        branches: All positive successor slots of the same mounted mission.

    Returns:
        Set of fields that disagree, including any branch mismatch.
    """
    mismatch = set()
    links = {}
    for key, value in embedded.items():
        name = key.removeprefix("m_")
        if name == "Id":
            continue
        if name.startswith("Next"):
            links.update({f"{name}{i}": v for i, v in enumerate(value) if v > 0})
        elif isinstance(value, list):
            offset = int(name == "MisStateNeedMove")
            columns = {f"{name}{i + offset}": v for i, v in enumerate(value)}
            if any(mounted.get(column) != v for column, v in columns.items()):
                mismatch.add(name)
            if any(column.startswith(name) and column not in columns for column in mounted):
                mismatch.add(name)
        elif mounted.get(name) != value:
            mismatch.add(name)
    if links != branches:
        mismatch.add("NextMisID (all branches)")
    return mismatch


def limit_fields(row):
    """List client-declared conditions beyond the ordinary minimum level and no loop."""
    result = {}
    for key, value in row.items():
        name = key.removeprefix("m_")
        if name == "Id":
            continue
        if isinstance(value, list):
            if values := sorted({i for i in value if i > 0}):
                result[name] = values
        elif name == "LowLevel":
            if value > 1:
                result[name] = value
        elif name == "IsLoop":
            if value == 1:
                result[name] = value
        elif value >= 0:
            result[name] = value
    return result


def parent_relation(mounted, declared):
    """Classify set agreement separately from the OR and AND semantics."""
    if mounted == declared:
        return "same_parents" if mounted else "no_parents"
    if not mounted:
        return "hidden_parents"
    if not declared:
        return "graph_only_parents"
    if mounted < declared:
        return "limit_adds_parents"
    if declared < mounted:
        return "graph_adds_parents"
    return "different_parents"


def fields_positive(row):
    """Identify reward families independently of their economic magnitudes."""
    return {
        key.removeprefix("m_")
        for key, value in row.items()
        if key != "m_Id" and (any(i > 0 for i in value) if isinstance(value, list) else value > 0)
    }


def load_tables(apk, schema, tables=TABLES):
    """Decode only the selected JD tables using the existing checked reader."""
    import UnityPy

    with ZipFile(apk) as archive:
        data = UnityPy.load(archive.read("assets/ResData/common/table.data"))
        return {name: read_table(data, schema, name, "JD") for name in tables}


def mounted_rows(root, schema, selected):
    """Compare every common scalar and indexed field in all mounted languages.

    Args:
        root: Mounted numeric resource tree.
        schema: Numeric field declarations for the matching offline version.
        selected: Mission IDs to resolve in every available locale.

    Returns:
        Mission IDs and their local integer fields, excluding absent rows.
    """
    columns = [
        field.removeprefix("m_")
        for kind, field in table_fields(schema, "MisBase")
        if not kind.endswith("[]") and field != "m_Id"
    ]
    columns.extend(f"LogicID{i}" for i in range(3))
    columns.extend(f"MisStateNeedMove{i}" for i in range(1, 5))
    rows = localized_rows(root, "MisBase", selected, tuple(columns), optional=True, canonical_integers=True)
    return {key: {name: int(value) for name, value in row.items()} for key, row in rows.items()}


def summarize(ids, bases, limits, bonuses, mounted, graph, incoming, rules, rewards):
    """Count comparable references and differences without modifying any offers.

    Args:
        ids: Mission IDs for a single scope.
        bases: Offline mission rows.
        limits: Numeric requirements keyed by limit ID.
        bonuses: Reward candidates keyed by bonus ID.
        mounted: Current numeric mission fields by mission ID.
        graph: Mounted successor graph.
        incoming: Mounted predecessors by mission.
        rules: Author settings by mission.
        rewards: Local fixed awards by bonus ID.

    Returns:
        Independent counts of source coverage, gate shapes and reward constraints.
    """
    counts, mismatches, conditions, relations, reward_fields, shapes, award_matches = (Counter() for _ in range(7))
    hidden = []
    for key in sorted(ids):
        base = bases.get(key)
        if base is None or key not in mounted or key not in graph:
            counts["base_missing"] += 1
            continue
        differences = compare_base(base, mounted[key], graph[key][1])
        if differences:
            counts["base_mismatch"] += 1
            mismatches.update(differences)
            continue
        counts["base_exact"] += 1
        if rule := rules.get(key):
            actual = {name: base[f"m_{source}"] for name, source in (("limit_id", "LimitID"), ("bonus_id", "BonusID"))}
            actual["logic_id"] = base["m_LogicID"][0]
            if all(rule.get(name) == value for name, value in actual.items()):
                counts["authored_rule_references_exact"] += 1
            else:
                counts["authored_rule_references_different"] += 1
        if (limit := limits.get(base["m_LimitID"])) is not None:
            counts["limit_resolved"] += 1
            fields = limit_fields(limit)
            conditions.update(fields.keys())
            shapes.update(["+".join(sorted(fields)) or "ordinary"])
            declared = set(fields.get("PreMisIDOr", [])) | set(fields.get("PreMisIDAnd", []))
            relation = parent_relation(set(incoming[key]), declared)
            relations[relation] += 1
            if relation == "hidden_parents":
                hidden.append(key)
        else:
            counts["limit_missing"] += 1
        if base["m_BonusID"] <= 0:
            counts["bonus_unreferenced"] += 1
            continue
        bonus = bonuses.get(base["m_BonusID"])
        if bonus is None:
            counts["bonus_missing"] += 1
            continue
        counts["bonus_resolved"] += 1
        fields = fields_positive(bonus)
        reward_fields.update(fields)
        if not fields:
            counts["bonus_no_positive_fields"] += 1
        if any(bonus.get(field, 0) < 0 for field in ("m_Exp", "m_Money", "m_SkillSoul")):
            counts["bonus_negative_currency"] += 1
            continue
        try:
            fixed = fixed_rewards(base["m_BonusID"], bonus)
        except ValueError:
            counts["bonus_conditional_or_invalid_pairs"] += 1
            continue
        if fields & {"BindYuanBao", "Sense", "TitleID"}:
            counts["bonus_additional_reward_fields"] += 1
            continue
        counts["bonus_fixed_supported_shape"] += 1
        if authored := rewards.get(base["m_BonusID"]):
            default = {"experience": 0, "silver": 0, "skill_soul": 0, "items": []}
            source = default | fixed
            target = default | authored
            differences = {field for field in source.keys() | target.keys() if source.get(field) != target.get(field)}
            award_matches.update(differences or {"exact"})
    return {
        "missions": len(ids),
        "counts": counts,
        "base_mismatched_fields": mismatches,
        "limit_fields": conditions,
        "limit_shapes": shapes,
        "parent_relations": relations,
        "hidden_parent_examples": hidden[:20],
        "bonus_fields": reward_fields,
        "fixed_reward_author_differences": award_matches,
    }


def audit(apk, schema, root, baseline, package_dir, examples=()):
    """Check the saved package against locally supplied offline and CDN catalogs.

    Args:
        apk: Local build used for reference only.
        schema: Matching numeric table declarations.
        root: Mounted resources used by the server.
        baseline: Original unassigned worklist.
        package_dir: Directory with the compiled plan and post-load audit.
        examples: IDs to explain individually in the output.

    Returns:
        Summary by scope plus the requested individual diagnostics.

    Raises:
        ValueError: The package disagrees with the worklist or verified coverage.
    """
    baseline_ids = {row["mission_id"] for row in json.loads(baseline.read_text())["missions"]}
    package = read_package(package_dir)
    if package.selected != package.active or baseline_ids != package.active | package.remaining:
        raise ValueError("Package coverage differs from baseline")
    decoded = load_tables(apk, schema)
    base, limits, bonuses = (decoded[name][0] for name in TABLES)
    selected = baseline_ids | set(examples)
    mounted = mounted_rows(root, schema, selected)
    graph = read_mission_links(root)
    incoming = predecessor_links(graph, selected)
    with (package_dir / "rules.toml").open("rb") as stream:
        rules = {row["mission_id"]: row for row in tomllib.load(stream)["rules"]}
    with (package_dir / "rewards.toml").open("rb") as stream:
        rewards = {int(key): row for key, row in tomllib.load(stream)["rewards"].items()}
    if rules.keys() != package.active:
        raise ValueError("Rule set differs from post-load mission coverage")
    args = base, limits, bonuses, mounted, graph, incoming, rules, rewards
    evidence = {}
    for key in sorted(set(examples) & base.keys() & mounted.keys() & graph.keys()):
        row = base[key]
        if compare_base(row, mounted[key], graph[key][1]):
            evidence[key] = {"reason": "base_mismatch"}
            continue
        limit = limits.get(row["m_LimitID"])
        evidence[key] = {
            "limit_id": row["m_LimitID"],
            "limit": None if limit is None else limit_fields(limit),
            "minimum_level": None if limit is None else limit["m_LowLevel"],
            "bonus_id": row["m_BonusID"],
            "graph_parents": sorted(incoming[key]),
        }
    return {
        "tables": {name: metadata for name, (_, metadata) in decoded.items()},
        "baseline": summarize(baseline_ids, *args),
        "active": summarize(package.active, *args),
        "examples": evidence,
    }


def main():
    """Print deterministic evidence as JSON without modifying either source."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument(
        "--schema",
        type=Path,
        required=True,
        help="Matching schema metadata file, or - for stdin",
    )
    parser.add_argument("--catalog-root", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--example", type=int, action="append", default=[])
    args = parser.parse_args()
    summary = audit(
        args.apk,
        sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig"),
        args.catalog_root,
        args.baseline,
        args.package,
        args.example,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
