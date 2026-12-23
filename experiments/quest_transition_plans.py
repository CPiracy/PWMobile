"""Prepare private quest destinations by reconciling mounted and offline numeric references.

Destination identity is independent from entry permission. A future transition
must verify the exact source contact, movement, earned predecessor, callbacks,
loaded destination and private instance ownership before recording an arrival.
"""

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Annotated, Literal

from audit_mission_limits import compare_base, load_tables, mounted_rows
from inspect_dungeon_catalog import table_fields
from pydantic import Field

from pwm.config.base import Model, read_json_profile
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_destinations import locate_mission_destinations

Id = Annotated[int, Field(gt=0)]
Position = Annotated[list[float], Field(min_length=3, max_length=3)]
_SCENE_FIELDS = ("Type", "CopySceneID", "SourceSceneClass", "SceneResource", "SceneRuleID")
_ENTRY_FIELDS = tuple(f"Entry_{axis}" for axis in "xyz")
_NEAR_FIELDS = ("Near_SceneID", *(f"Near_{axis}" for axis in "xyz"))
_COPY_RUNTIME_FIELDS = ("ScriptID", "UseDefaultSendResult", "LastBossNpcID")


class EntrySource(Model):
    """The entry reference from the independently matched MisCopyScene row."""

    scene_class: Id
    npc_id: Id | None
    position: Position
    flight: Literal[0, 1]
    near_marker_matches: bool


class Destination(Model):
    """Exact scene class, copy identity and common mounted entry point."""

    scene_class: Id
    copy_scene_id: Id
    position: Position
    scene_resource: int
    scene_rule: int
    script_id: int
    enter_mode: int
    is_open: int
    default_result: int
    boss_npc_id: int


class TransitionParent(Model):
    """One exact graph predecessor and its mounted report contact."""

    mission_id: Id
    client: bool
    branches: list[str]
    report_scene: int
    report_npc: int
    report_position: Position
    report_flight: int


class TransitionPlan(Model):
    """Verified destination identity with independent unresolved entry conditions."""

    mission_id: Id
    logic_id: Id
    entry: EntrySource
    destination: Destination
    source_kind: Literal["mounted_correlated", "offline_recovered"]
    mounted_reason: str
    mounted_destination: Id | None
    mounted_candidates: list[Id]
    mounted_successor_contacts: list[Id]
    mounted_successor_targets: list[Id]
    matched_contacts: list[str]
    parents: list[TransitionParent]
    successors: dict[str, int]
    mission_script_id: int
    event_trigger_id: int
    auto_accept: int
    auto_commit: int
    blockers: list[str]
    required_runtime_facts: list[str]
    numeric_source_digest: str


class RejectedTransition(Model):
    """Refused or unavailable destination proof with explicit reasons."""

    mission_id: Id
    reasons: list[str]


class TransitionArtifact(Model):
    """Versioned numeric destination preparation artifact."""

    version: Literal[1] = 1
    schema_digest: str
    selected_ids: list[Id]
    plans: list[TransitionPlan]
    rejected: list[RejectedTransition]

    def verified_destinations(self):
        """Return destination identities for authoring, independently of entry eligibility."""
        return {plan.mission_id: plan.destination for plan in self.plans}


def _position(row, axis_fields):
    """Read a finite three-dimensional source point without choosing another point."""
    point = [float(row[field]) for field in axis_fields]
    if not all(math.isfinite(value) for value in point):
        raise ValueError("nonfinite_position")
    return point


def _same_point(first, second):
    """Compare decimal mounted coordinates with the same serialized float32 values."""
    return all(struct.pack("<f", x) == struct.pack("<f", y) for x, y in zip(first, second, strict=True))


def _contact(row, prefix, suffix=""):
    """Read numeric location and movement for one mounted mission contact."""
    flight_field = f"{prefix}{'PosIsFly' if prefix == 'Tar' else 'IsFly'}{suffix}"
    return (
        int(row[f"{prefix}NpcSceneID{suffix}"]),
        int(row[f"{prefix}NpcDataID{suffix}"]),
        _position(row, [f"{prefix}Pos{axis}{suffix}" for axis in "XYZ"]),
        int(row[flight_field]),
    )


def _copy_fields(schema):
    """Select all common scalar numeric CopyScene fields in the offline schema."""
    fields = tuple(
        field.removeprefix("m_")
        for kind, field in table_fields(schema, "CopyScene")
        if kind in ("sbyte", "byte", "short", "ushort", "int", "uint", "long", "ulong") and field != "m_Id"
    )
    if not {"IsOpen", "EnterMode"} <= set(fields):
        raise ValueError("Incomplete CopyScene numeric schema")
    return fields


def _destination_proof(source, scenes, copies, offline_scenes, offline_copies, copy_fields):
    """Require matching common destination identity, coordinates and copy profile."""
    key = source["m_SceneID"]
    mounted, original = scenes.get(key), offline_scenes.get(key)
    if mounted is None or original is None or original["m_Id"] != key:
        raise ValueError("scene_version_missing")
    position = _position(mounted, _ENTRY_FIELDS)
    offline_position = _position(original, [f"m_Entry{axis}" for axis in "XYZ"])
    if any(int(mounted[field]) != original.get(f"m_{field}") for field in _SCENE_FIELDS) or not _same_point(
        position, offline_position
    ):
        raise ValueError("scene_version_conflict")
    copy_id = int(mounted["CopySceneID"])
    if mounted["Type"] != "2" or copy_id <= 0 or -1 in position:
        raise ValueError("invalid_private_destination")
    copy, old_copy = copies.get(copy_id), offline_copies.get(copy_id)
    if copy is None or old_copy is None or old_copy["m_Id"] != copy_id:
        raise ValueError("copy_version_missing")
    if any(int(copy[field]) != old_copy.get(f"m_{field}") for field in copy_fields):
        raise ValueError("copy_version_conflict")
    return Destination(
        scene_class=key,
        copy_scene_id=copy_id,
        position=position,
        scene_resource=int(mounted["SceneResource"]),
        scene_rule=int(mounted["SceneRuleID"]),
        script_id=int(copy["ScriptID"]),
        enter_mode=int(copy["EnterMode"]),
        is_open=int(copy["IsOpen"]),
        default_result=int(copy["UseDefaultSendResult"]),
        boss_npc_id=int(copy["LastBossNpcID"]),
    )


def _entry_proof(source, destination, scene):
    """Preserve the exact entry contact and separately check the mounted portal marker."""
    position = _position(source, [f"m_EnterPos{axis}" for axis in "XYZ"])
    entry_scene, npc, flight = (source[f"m_Enter{name}"] for name in ("SceneID", "NpcDataID", "NpcIsFly"))
    if entry_scene <= 0 or entry_scene == destination.scene_class or -1 in position or flight not in (0, 1):
        raise ValueError("invalid_offline_entry")
    near_matches = int(scene["Near_SceneID"]) == entry_scene and _same_point(
        position, _position(scene, _NEAR_FIELDS[1:])
    )
    return EntrySource(
        scene_class=entry_scene,
        npc_id=npc if npc > 0 else None,
        position=position,
        flight=flight,
        near_marker_matches=near_matches,
    )


def _resolve_kind(mounted, destination):
    """Keep confirmed CDN destinations authoritative while filling absent ones."""
    if mounted["destination_scene"] is not None:
        if mounted["destination_scene"] != destination:
            raise ValueError("mounted_destination_conflict")
        return "mounted_correlated"
    candidates = mounted["portal_candidates"]
    if mounted["reason"] in ("ambiguous_portal", "portal_unconfirmed"):
        if destination not in candidates:
            raise ValueError("mounted_portal_conflict")
    elif mounted["reason"] != "missing_target":
        raise ValueError("mounted_destination_unverified")
    return "offline_recovered"


def _entry_requirements(entry, destination, row, placement, parents):
    """Separate destination proof from current entry, callback and movement obligations."""
    matches, blockers = [], []
    for prefix, suffix in (("Acept", ""), ("Tar", "0")):
        scene, npc, point, flight = _contact(placement, prefix, suffix)
        if scene == entry.scene_class and npc == entry.npc_id and _same_point(point, entry.position):
            matches.append(prefix)
            if flight != entry.flight:
                blockers.append("entry_flight_conflict")
    if not matches:
        blockers.append("entry_contact_unverified")
    if not entry.near_marker_matches:
        blockers.append("entry_marker_unverified")
    if entry.flight:
        blockers.append("flight_required")
    if entry.npc_id is None:
        blockers.append("entry_actor_unverified")
    if int(row["AutoAccept"]) == 1 and not any(p.report_scene == entry.scene_class for p in parents):
        blockers.append("parent_source_scene_unverified")
    if int(row["ScriptID"]) > 0:
        blockers.append("script_callback_unverified")
    if int(row["EventTriggerID"]) > 0:
        blockers.append("event_callback_unverified")
    if destination.script_id > 0:
        blockers.append("copy_callback_unverified")
    if int(row["AutoComit"]) != 1:
        blockers.append("additional_completion_required")
    if destination.enter_mode != 1 or destination.is_open != 1:
        blockers.append("copy_admission_unverified")
    return matches, list(dict.fromkeys(blockers))


def _plan(key, offline, mounted, catalog, rows, placements, incoming, scenes, copies, copy_fields, evidence):
    """Compile a checked chain from mission logic reference to private copy identity."""
    base, refs, old_scenes, old_copies = offline
    row = rows[key]
    if key not in base or key not in mounted or compare_base(base[key], mounted[key], catalog[key][1]):
        raise ValueError("base_version_conflict")
    logic = int(row["LogicID0"])
    if logic <= 0 or any(int(row[f"LogicID{i}"]) > 0 for i in (1, 2)):
        raise ValueError("ambiguous_copy_objective")
    source = refs.get(logic)
    if source is None or source["m_Id"] != logic:
        raise ValueError("offline_copy_reference_missing")
    destination = _destination_proof(source, scenes, copies, old_scenes, old_copies, copy_fields)
    kind = _resolve_kind(evidence, destination.scene_class)
    entry = _entry_proof(source, destination, scenes[destination.scene_class])
    parents = []
    for parent, branches in sorted(incoming[key].items()):
        report_scene, report_npc, report_position, report_flight = _contact(placements[parent], "Comit")
        parents.append(
            TransitionParent(
                mission_id=parent,
                client=catalog[parent][0],
                branches=sorted(branches),
                report_scene=report_scene,
                report_npc=report_npc,
                report_position=report_position,
                report_flight=report_flight,
            )
        )
    matches, blockers = _entry_requirements(entry, destination, row, placements[key], parents)
    if entry.scene_class not in scenes or scenes[entry.scene_class]["Type"] not in ("0", "1"):
        blockers.append("public_source_unverified")
    successor_scenes = evidence["successor_scenes"] + evidence["successor_target_scenes"]
    if successor_scenes and destination.scene_class not in successor_scenes:
        blockers.append("successor_scene_unverified")
    digest = hashlib.sha256(
        json.dumps(
            [base[key], source, mounted[key], scenes[destination.scene_class], copies[destination.copy_scene_id]],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return TransitionPlan(
        mission_id=key,
        logic_id=logic,
        entry=entry,
        destination=destination,
        source_kind=kind,
        mounted_reason=evidence["reason"],
        mounted_destination=evidence["destination_scene"],
        mounted_candidates=evidence["portal_candidates"],
        mounted_successor_contacts=evidence["successor_scenes"],
        mounted_successor_targets=evidence["successor_target_scenes"],
        matched_contacts=matches,
        parents=parents,
        successors=catalog[key][1],
        mission_script_id=int(row["ScriptID"]),
        event_trigger_id=int(row["EventTriggerID"]),
        auto_accept=int(row["AutoAccept"]),
        auto_commit=int(row["AutoComit"]),
        blockers=blockers,
        required_runtime_facts=[
            "earned_parent_and_admission",
            "source_actor_and_movement",
            "supported_entry_and_destination_terrain",
            "exact_copy_identity",
            "role_owned_private_instance",
            "acknowledged_arrival_receipt",
        ],
        numeric_source_digest=digest,
    )


def compile_transition_plans(root, apk, schema, ids):
    """Resolve type-7 destinations from version-matched offline numeric data.

    Args:
        root: Mounted numeric resource tree.
        apk: Operator-selected offline source used to read absent numeric tables.
        schema: Matching numeric field declarations from the same source.
        ids: Selected mission IDs under destination review.

    Returns:
        Versioned preparation artifact. Confirmed destinations do not imply
        entry permission, completed callbacks or allowed instance restoration.
    """
    selected = sorted(set(ids))
    catalog = read_mission_links(root)
    valid = {key for key in selected if key in catalog and not catalog[key][0] and catalog[key][2][1] == 7}
    rejected = [
        RejectedTransition(mission_id=key, reasons=["not_server_copy_objective"])
        for key in selected
        if key not in valid
    ]
    plans = []
    if valid:
        table_names = ("MisBase", "MisCopyScene", "SceneClass", "CopyScene")
        tables = load_tables(apk, schema, table_names)
        offline = tuple(tables[name][0] for name in table_names)
        mounted = mounted_rows(root, schema, valid)
        rows = read_mission_server_rows(root)
        incoming = predecessor_links(catalog, valid)
        placements = read_mission_contacts(root, valid | {parent for key in valid for parent in incoming[key]})
        copy_fields = _copy_fields(schema)
        scenes = localized_rows(root, "SceneClass", None, (*_SCENE_FIELDS, *_ENTRY_FIELDS, *_NEAR_FIELDS))
        copies = localized_rows(root, "CopyScene", None, (*copy_fields, *_COPY_RUNTIME_FIELDS), canonical_integers=True)
        evidence = locate_mission_destinations(root, valid, catalog=catalog)
        for key in sorted(valid):
            try:
                plans.append(
                    _plan(
                        key,
                        offline,
                        mounted,
                        catalog,
                        rows,
                        placements,
                        incoming,
                        scenes,
                        copies,
                        copy_fields,
                        evidence[key],
                    )
                )
            except ValueError as error:
                rejected.append(RejectedTransition(mission_id=key, reasons=[str(error)]))
    return TransitionArtifact(
        schema_digest=hashlib.sha256(schema.encode()).hexdigest(),
        selected_ids=selected,
        plans=plans,
        rejected=sorted(rejected, key=lambda row: row.mission_id),
    )


def load_transition_plans(root, apk, schema, path, *, expected_ids=None):
    """Reload only an exact reproduction of the current numeric destination proofs."""
    artifact = TransitionArtifact.model_validate(read_json_profile(Path(path)))
    if expected_ids is not None and set(expected_ids) != set(artifact.selected_ids):
        raise ValueError("Unexpected transition plan selection")
    current = compile_transition_plans(root, apk, schema, artifact.selected_ids)
    if current != artifact:
        raise ValueError("Transition plan does not match the mounted numeric source")
    return current


def main():
    """Export or verify an offline-correlated numeric destination artifact."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Mounted CDN resource root")
    parser.add_argument("--apk", type=Path, required=True, help="Matching offline source")
    parser.add_argument("--schema", type=Path, required=True, help="Matching table declarations")
    parser.add_argument("--mission", type=int, action="append", help="Select destination mission ID")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="Write the destination preparation artifact")
    mode.add_argument("--verify", type=Path, help="Recheck a destination preparation artifact")
    args = parser.parse_args()
    schema = args.schema.read_text(encoding="utf-8-sig")
    if args.output:
        if not args.mission:
            parser.error("--output requires at least one --mission")
        artifact = compile_transition_plans(args.root, args.apk, schema, args.mission)
        args.output.write_text(artifact.model_dump_json(indent=2) + "\n", encoding="utf-8")
    else:
        artifact = load_transition_plans(args.root, args.apk, schema, args.verify, expected_ids=args.mission)
    print(
        f"plans={len(artifact.plans)} offline_recovered={sum(p.source_kind == 'offline_recovered' for p in artifact.plans)} "
        f"rejected={len(artifact.rejected)}"
    )


if __name__ == "__main__":
    main()
