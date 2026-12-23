"""Describe connected scripted quest families using numeric mounted evidence."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from quest_actions import _numeric_table

from pwm.config.mission_catalog import localized_rows, read_mission_links, read_mission_server_rows

_SCENE_FIELDS = ("AceptNpcSceneID", "ComitNpcSceneID", *(f"TarNpcSceneID{i}" for i in range(3)))


def _components(ids, neighbours):
    """Yield disjoint, weakly connected components in stable ID order."""
    remaining = set(ids)
    while remaining:
        start = min(remaining)
        component, queue = {start}, [start]
        remaining.remove(start)
        while queue:
            adjacent = neighbours[queue.pop()] & remaining
            remaining.difference_update(adjacent)
            component.update(adjacent)
            queue.extend(adjacent)
        yield component


def _scene_references(root, ids):
    """Resolve dictionary scene references through SceneClass to CopyScene.

    Args:
        root: Mounted numeric resource directory.
        ids: Scripted mission IDs.

    Returns:
        Per-mission references and evidence errors, plus copies by script ID.
        Scene references are hints; they do not prove objective ownership.
    """
    contacts, contact_errors, _ = _numeric_table(root, "MisDictionary", ids, _SCENE_FIELDS)
    scene_ids = {row[field] for row in contacts.values() for field in _SCENE_FIELDS if row[field] > 0}
    scenes, scene_errors, _ = _numeric_table(root, "SceneClass", scene_ids, ("Type", "CopySceneID"))
    copies = localized_rows(root, "CopyScene", None, ("ScriptID",), optional=True, canonical_integers=True)
    by_script = defaultdict(list)
    for key, row in sorted(copies.items()):
        if int(row["ScriptID"]) > 0:
            by_script[str(int(row["ScriptID"]))].append(key)
    references = defaultdict(list)
    errors = defaultdict(list)
    for key, reason in contact_errors.items():
        errors[key].append({"table": "MisDictionary", "reason": reason})
    for key, row in contacts.items():
        for field in _SCENE_FIELDS:
            scene = row[field]
            if scene <= 0:
                continue
            if scene not in scenes:
                errors[key].append({"table": "SceneClass", "id": scene, "reason": scene_errors[scene]})
                continue
            copy = scenes[scene]["CopySceneID"]
            if copy <= 0:
                continue
            if copy not in copies:
                errors[key].append({"table": "CopyScene", "id": copy, "reason": "missing_row"})
                continue
            references[key].append(
                dict(
                    field=field,
                    scene_class=scene,
                    scene_type=scenes[scene]["Type"],
                    copy_id=copy,
                    copy_script_id=int(copies[copy]["ScriptID"]),
                )
            )
    return references, errors, dict(by_script)


def _edge(catalog, source, target, branch):
    """Preserve the exact branch and distinguish known client/server endpoints."""
    return dict(
        source=source,
        target=target,
        branch=branch,
        source_client=catalog[source][0],
        target_client=catalog[target][0] if target in catalog else None,
    )


def _step_facts(key, catalog, rows, triggers):
    """Return the numeric mission configuration of a known graph endpoint."""
    row = rows[key]
    client, _, types = catalog[key]
    return dict(
        client=client,
        mission_type=types[0],
        logic_type=types[1],
        script_id=int(row["ScriptID"]),
        logic_ids=[int(row[f"LogicID{i}"]) for i in range(3)],
        auto_accept=int(row["AutoAccept"]),
        accept_trigger=int(triggers[key]["AutoAcceptTrigerType"]),
        auto_commit=int(row["AutoComit"]),
        event_trigger_id=int(row["EventTriggerID"]),
        limit_id=int(row["LimitID"]),
        bonus_id=int(row["BonusID"]),
        can_abandon=int(row["IsCanAbandon"]),
    )


def review_script_groups(root, *, pending=None):
    """Group same-script missions only where actual successor edges connect them.

    Args:
        root: Mounted numeric resource directory.
        pending: Optional mapping of pending server mission IDs to report rows.

    Returns:
        JSON-compatible groups, step evidence, boundaries and frontier counts.
        The output records script references and unresolved data only; it does
        not create admission rules or infer script completion.
    """
    root = Path(root)
    pending = {} if pending is None else {int(key): row for key, row in pending.items()}
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", set(catalog), ("AutoAcceptTrigerType",), canonical_integers=True)
    scripts = {key: int(row["ScriptID"]) for key, row in rows.items() if int(row["ScriptID"]) > 0}
    ids_by_script = defaultdict(set)
    neighbours, incoming, outgoing = defaultdict(set), defaultdict(list), defaultdict(list)
    for key, script in scripts.items():
        ids_by_script[script].add(key)
    for source, (_, branches, _) in catalog.items():
        for branch, target in sorted(branches.items()):
            if source not in scripts and target not in scripts:
                continue
            edge = _edge(catalog, source, target, branch)
            outgoing[source].append(edge)
            incoming[target].append(edge)
            if source in scripts and scripts[source] == scripts.get(target):
                neighbours[source].add(target)
                neighbours[target].add(source)
    references, errors, copies = _scene_references(root, set(scripts))
    groups = []
    for script, ids in sorted(ids_by_script.items()):
        for component in _components(ids, neighbours):
            steps, internal, entries, exits = {}, [], [], []
            reasons = Counter()
            for key in sorted(component):
                steps[str(key)] = dict(
                    _step_facts(key, catalog, rows, triggers),
                    copy_references=[dict(ref, same_script=ref["copy_script_id"] == script) for ref in references[key]],
                    evidence_errors=errors[key],
                )
                if key in pending:
                    reason = pending[key].get("reason", "unknown")
                    steps[str(key)]["pending_reason"] = reason
                    steps[str(key)]["pending_goal"] = pending[key].get("goal")
                    reasons[reason] += 1
                entries.extend(edge for edge in incoming[key] if edge["source"] not in component)
                for edge in outgoing[key]:
                    (internal if edge["target"] in component else exits).append(edge)
            entry_ids = {edge["target"] for edge in entries}
            exit_ids = {edge["source"] for edge in exits}
            for key in sorted(component):
                role = [name for name, ids in (("entry", entry_ids), ("exit", exit_ids)) if key in ids]
                steps[str(key)]["roles"] = role or ["internal"]
            boundaries = {edge["source"] for edge in entries} | {edge["target"] for edge in exits}
            boundary_missions = {
                str(key): _step_facts(key, catalog, rows, triggers) if key in catalog else None
                for key in sorted(boundaries)
            }
            groups.append(
                dict(
                    script_id=script,
                    mission_ids=sorted(component),
                    steps=steps,
                    boundary_missions=boundary_missions,
                    entries=entries,
                    exits=exits,
                    edges=internal,
                    roots=[k for k in sorted(component) if not incoming[k]],
                    terminals=[k for k in sorted(component) if not outgoing[k]],
                    pending_reasons=dict(reasons),
                    blockers=["unknown_script_behavior"],
                )
            )
    summary = dict(
        scripted_missions=len(scripts),
        script_ids=len(ids_by_script),
        groups=len(groups),
        client_steps=sum(catalog[key][0] for key in scripts),
        copy_referenced_missions=sum(bool(references[key]) for key in scripts),
        pending_scripted=len(set(pending) & scripts.keys()),
        pending_groups=sum(bool(group["pending_reasons"]) for group in groups),
        pending_reasons=dict(Counter(pending[key].get("reason", "unknown") for key in pending if key in scripts)),
        script_counts={str(script): len(ids) for script, ids in sorted(ids_by_script.items())},
    )
    return dict(
        summary=summary,
        groups=groups,
        copies_by_script=copies,
        copy_reference_path=["MisDictionary", "SceneClass", "CopyScene"],
        objective_copy_table_present=bool(
            list((root / "UpdateResPackage/ResData").glob("*/Table/MisCopyScene_JD.txt"))
        ),
    )


def main():
    """Print a numeric JSON report for the mounted catalog and optional frontier."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Mounted CDN resource root")
    parser.add_argument("--batch-report", type=Path, help="Compiled batch JSON containing pending missions")
    parser.add_argument("--output", type=Path, help="Write the complete JSON report to this file")
    args = parser.parse_args()
    pending = json.loads(args.batch_report.read_text(encoding="utf-8"))["pending"] if args.batch_report else None
    result = review_script_groups(args.root, pending=pending)
    payload = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
        print(json.dumps(result["summary"], sort_keys=True))
    else:
        print(payload)


if __name__ == "__main__":
    main()
