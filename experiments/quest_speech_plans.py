"""Prepare role-specific speaking operations and unresolved source requirements.

A checked contact can be bound by an authored scene profile. The preparation
artifact never creates actors, satisfies a condition or completes a dialogue.
The runtime must independently check the admitted role, scene, actor lifecycle,
interaction and any remaining event, script or gate requirements.
"""

import argparse
import hashlib
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from audit_mission_limits import limit_fields, load_tables
from audit_mission_targets import (
    COMMON_ACTOR,
    COMMON_SCENE,
    numeric_comparison,
    point_fields,
    same_float,
    scene_evidence,
    source_placements,
)
from compile_quest_access import GatePolicy, build_records
from pydantic import Field
from quest_dialogue_contacts import _read_partitioned, review_contacts

from pwm.config.base import Model, read_json_profile
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_dialogues import (
    additional_conversation_checks,
    dialogue_line_groups,
    dialogue_membership,
    review_dialogue_events,
)

Id = Annotated[int, Field(gt=0)]
Position = Annotated[list[float], Field(min_length=3, max_length=3)]
_ROLES = (("giver", "Acept", ""), ("delivery", "Comit", ""), ("primary", "Tar", "0"))
_CLIENT_FIELDS = (
    "DataID",
    "FlyDataID",
    "SceneID",
    "PosX",
    "PosY",
    "PosZ",
    "FlyStat",
    "CreateMisId",
    "CreateMisState",
    "RemoveMisId",
    "RemoveMisState",
    "FellowDistance",
    "FellowDir",
    "QiYuTargetID",
    "CreatType",
    "NoCutOut",
    "ForbidSceneType0",
    "ForbidSceneType1",
    "ForbidSceneType2",
    "MinCreateDate",
    "MaxCreateDate",
)
_ACTOR_FIELDS = (*COMMON_ACTOR, "DialogID", "ScriptID", "IsBoss", "SkillstrategyIndex", "MissionNpcFlag")


class ActorFacts(Model):
    """Current numeric actor identity and independently compared attributes."""

    actor_id: Id
    dialog_id: int
    radius: float
    npc_type: int
    force: int
    combat: int
    level: int
    script_id: int
    boss: int
    skill_strategy: int
    mission_flag: int
    comparison: str


class CalendarBoundary(Model):
    """An exact published calendar boundary without an assumed timezone."""

    year: int
    month: int
    day: int
    hour: int
    minute: int
    second: int


class ClientLifecycle(Model):
    """Exact mission-scoped actor creation and removal conditions."""

    fly_data_id: int
    flight: int
    create_mission_id: int
    create_state: int
    remove_mission_id: int
    remove_state: int
    fellow_distance: float
    fellow_direction: float
    adventure_target: int
    create_type: int
    no_cut_out: int
    excluded_scene_types: list[int]
    min_create_date: CalendarBoundary | None
    max_create_date: CalendarBoundary | None


class LifecycleOrder(Model):
    """Graph-only evidence for the order of the creation and removal events."""

    create_path: list[Id] | None
    remove_path: list[Id] | None
    confirmed: bool


class ContactPlacement(Model):
    """An independently matched numeric placement, preserving scope and height."""

    source: Literal["scene_npc", "client_npc"]
    placement_id: Id
    position: Position
    lifecycle: ClientLifecycle | None = None
    lifecycle_order: LifecycleOrder | None = None
    source_error: str | None = None


class ContactBinding(Model):
    """One localized role contact and the evidence available for actor binding."""

    actor_id: Id | None
    scene_id: Id | None
    scene_kind: str | None
    position: Position | None
    flight: int
    membership: bool
    actor: ActorFacts | None
    placements: list[ContactPlacement]
    complete: bool


class SpeakerLine(Model):
    """Numeric speaker reference without the line text."""

    line_id: Id
    speaker_type: int
    speaker_id: int


class SpeakerGroup(Model):
    """An independently agreed acceptance, option or delivery group."""

    group_id: Id | None
    lines: list[SpeakerLine]
    addressed_actor: Id | None
    lone_addressed_actor: bool
    hero_only: bool


class DialogueGroups(Model):
    """Distinct source groups for the three dialogue phases."""

    accept: SpeakerGroup
    option: SpeakerGroup
    report: SpeakerGroup


class GateAccess(Model):
    """Translated conditions validated by the existing admission compiler."""

    min_level: int = 1
    professions: list[int] = Field(default_factory=list)
    any_of: list[Id] = Field(default_factory=list)
    all_of: list[Id] = Field(default_factory=list)
    excluded: list[Id] = Field(default_factory=list)


class GateReview(Model):
    """Independent admission translation and the numeric conditions still required."""

    limit_id: Id | None
    relation: str | None
    blocked: list[str]
    local: list[str]
    duplicates: list[str]
    translated: GateAccess | None
    numeric_conditions: dict[str, int | list[int]]


class EventStep(Model):
    """One numeric event-to-behavior reference from the offline source."""

    slot: int
    event_type: int
    behavior_id: int
    behavior_type: int | None
    parameters: list[int] | None


class DialogueEvent(Model):
    """Local dialogue contract and separate unexecuted event program references."""

    event_id: Id
    local_dialogue_contract: bool
    program_status: Literal["missing", "complete_numeric", "incomplete_numeric"]
    program: list[EventStep]


class SpeechParent(Model):
    """Actual mounted predecessor edge, including client ownership."""

    mission_id: Id
    client: bool
    branches: list[str]
    report_actor_id: int | None
    report_scene_id: int | None
    report_position: Position | None
    report_flight: int | None


class SpeechPlan(Model):
    """Role-specific speaking preparation, including partial bindings."""

    mission_id: Id
    mission_type: int
    logic_type: int
    logic_ids: list[int]
    recipient_kind: Literal["exact_target", "report_only", "unverified"]
    acceptance: Literal["manual", "automatic", "unverified"]
    giver: ContactBinding | None
    delivery: ContactBinding | None
    primary: ContactBinding | None
    groups: DialogueGroups
    parents: list[SpeechParent]
    outgoing: dict[str, int]
    auto_accept: int
    auto_commit: int
    accept_trigger: int
    script_id: Id | None
    event: DialogueEvent | None
    admission: GateReview
    ordinary_recipient: bool
    lone_recipient: bool
    contact_source_confirmed: bool
    ready_to_bind: bool
    blockers: list[str]

    def receipt_definition(self):
        """Identify the current plan for a future role-scoped execution receipt."""
        return hashlib.sha256(("speech-plan-v1:" + self.model_dump_json()).encode()).hexdigest()


class SpeechArtifact(Model):
    """Versioned speaking plan artifact, covering every selected server mission."""

    version: Literal[1] = 1
    schema_digest: str
    selected_ids: list[Id]
    plans: list[SpeechPlan]
    rejected: dict[str, str]

    def confirmed_contacts(self):
        """Return independently confirmed recipient plans, including blocked operations."""
        return {plan.mission_id: plan for plan in self.plans if plan.contact_source_confirmed}


def _actor(key, mounted, offline):
    """Preserve mounted actor attributes and reuse the offline numeric comparison."""
    row = mounted.get(key)
    if row is None:
        return None
    comparison, _ = numeric_comparison(offline.get(key), row, COMMON_ACTOR)
    return ActorFacts(
        actor_id=key,
        dialog_id=int(row["DialogID"]),
        radius=float(row["DialogRadius"]),
        npc_type=int(row["NpcType"]),
        force=int(row["ForceId"]),
        combat=int(row["CombatNPC"]),
        level=int(row["Level"]),
        script_id=int(row["ScriptID"]),
        boss=int(row["IsBoss"]),
        skill_strategy=int(row["SkillstrategyIndex"]),
        mission_flag=int(row["MissionNpcFlag"]),
        comparison=comparison,
    )


def _calendar_boundary(value):
    """Parse the exact localized date format, preserving the absent sentinel."""
    if value == "-1":
        return None
    date = datetime.strptime(value, "%Y%m%d-%H:%M:%S")
    return CalendarBoundary(
        year=date.year, month=date.month, day=date.day, hour=date.hour, minute=date.minute, second=date.second
    )


def _lifecycle(row):
    """Retain every mounted actor creation, removal and movement condition."""
    return ClientLifecycle(
        fly_data_id=int(row["FlyDataID"]),
        flight=int(row["FlyStat"]),
        create_mission_id=int(row["CreateMisId"]),
        create_state=int(row["CreateMisState"]),
        remove_mission_id=int(row["RemoveMisId"]),
        remove_state=int(row["RemoveMisState"]),
        fellow_distance=float(row["FellowDistance"]),
        fellow_direction=float(row["FellowDir"]),
        adventure_target=int(row["QiYuTargetID"]),
        create_type=int(row["CreatType"]),
        no_cut_out=int(row["NoCutOut"]),
        excluded_scene_types=[int(row[f"ForbidSceneType{i}"]) for i in range(3)],
        min_create_date=_calendar_boundary(row["MinCreateDate"]),
        max_create_date=_calendar_boundary(row["MaxCreateDate"]),
    )


def _same_point(first, second):
    """Require exact offline serialized coordinate agreement, including height."""
    return all(same_float(a, b) for a, b in zip(first, second, strict=True))


def _linear_path(catalog, incoming, start, end):
    """Follow only unique unconditional mounted graph edges between two milestones."""
    if start not in catalog or end not in catalog:
        return None
    path, seen = [start], {start}
    while path[-1] != end:
        current = path[-1]
        links = catalog[current][1]
        if set(links) != {"NextMisID0"}:
            return None
        child = links["NextMisID0"]
        if child not in catalog or child in seen or incoming[child] != {current: ["NextMisID0"]}:
            return None
        seen.add(child)
        path.append(child)
    return path


def _lifecycle_order(life, mission, role, catalog, incoming):
    """Prepare phase-sensitive graph evidence without assuming spawn execution."""
    created = life.create_mission_id
    removed = life.remove_mission_id
    create_path = [] if created == -1 and life.create_state == -1 else _linear_path(catalog, incoming, created, mission)
    remove_path = [] if removed == -1 and life.remove_state == -1 else _linear_path(catalog, incoming, mission, removed)
    create_ok = create_path is not None and (not create_path or life.create_state in (1, 2, 4))
    remove_ok = remove_path is not None and (not remove_path or life.remove_state in (1, 2, 4))
    if created == mission:
        create_ok = role != "giver" and life.create_state == 1
    if removed == mission:
        remove_ok = life.remove_state in (1, 2, 4) if role == "giver" else life.remove_state == 4
    return LifecycleOrder(create_path=create_path, remove_path=remove_path, confirmed=create_ok and remove_ok)


def _placements(point, static, client):
    """Match exact positions without selecting among alternatives or changing height."""
    npc, scene, pos = point["npc_id"], point["scene_id"], point["position"]
    if pos is None:
        return []
    result = [
        ContactPlacement(source="scene_npc", placement_id=item["placement_id"], position=list(item["position"]))
        for item in static.get(npc, {}).get(scene, {}).get("positions", ())
        if _same_point(pos, item["position"])
    ]
    for key, row in client.get((npc, scene), ()):
        actual = [float(row[f"Pos{axis}"]) for axis in "XYZ"]
        if _same_point(pos, actual):
            try:
                lifecycle = _lifecycle(row)
                result.append(
                    ContactPlacement(source="client_npc", placement_id=key, position=actual, lifecycle=lifecycle)
                )
            except ValueError:
                result.append(
                    ContactPlacement(
                        source="client_npc", placement_id=key, position=actual, source_error="invalid_client_lifecycle"
                    )
                )
    return result


def _binding(point, member, actors, static, clients, scenes):
    """Construct an independent contact binding without supplying a missing actor."""
    npc, scene, position, flight = (point[name] for name in ("npc_id", "scene_id", "position", "flight"))
    if npc <= 0 and scene <= 0 and position is None:
        return None
    actor = actors.get(npc)
    places = _placements(point, static, clients)
    kind = scenes.get(scene, {}).get("kind")
    complete = bool(
        npc > 0
        and scene > 0
        and position is not None
        and member
        and actor
        and actor.comparison == "exact"
        and actor.radius > 0
        and len(places) == 1
        and not places[0].source_error
        and kind
    )
    return ContactBinding(
        actor_id=npc if npc > 0 else None,
        scene_id=scene if scene > 0 else None,
        scene_kind=kind,
        position=list(position) if position is not None else None,
        flight=flight,
        membership=member,
        actor=actor,
        placements=places,
        complete=complete,
    )


def _group(group_id, groups, actor):
    """Bind numeric speaker lines to their specific dialogue phase and actor."""
    raw = groups.get(group_id, ())
    speakers = {(kind, npc) for _, kind, npc in raw}
    addressed = actor is not None and (0, actor) in speakers
    return SpeakerGroup(
        group_id=group_id if group_id > 0 else None,
        lines=[SpeakerLine(line_id=line, speaker_type=kind, speaker_id=npc) for line, kind, npc in raw],
        addressed_actor=actor if addressed else None,
        lone_addressed_actor=bool(addressed and not speakers - {(0, actor), (1, -1)}),
        hero_only=speakers == {(1, -1)},
    )


def _event(event_id, locally_verified, events, behaviors):
    """Preserve numeric event slots, independently of any local conversation contract."""
    if event_id <= 0:
        return None
    row = events.get(event_id)
    if row is None or row.get("m_Id") != event_id:
        return DialogueEvent(
            event_id=event_id, local_dialogue_contract=locally_verified, program_status="missing", program=[]
        )
    types, refs = row.get("m_EventType", []), row.get("m_BehaviorID", [])
    complete = len(types) == len(refs)
    result = []
    for index, (kind, ref) in enumerate(zip(types, refs)):
        if kind == ref == -1:
            continue
        behavior = behaviors.get(ref)
        verified = kind >= 0 and ref > 0 and behavior is not None and behavior.get("m_Id") == ref
        complete &= verified
        result.append(
            EventStep(
                slot=index,
                event_type=kind,
                behavior_id=ref,
                behavior_type=behavior["m_Type"] if verified else None,
                parameters=behavior["m_Param"] if verified else None,
            )
        )
    return DialogueEvent(
        event_id=event_id,
        local_dialogue_contract=locally_verified,
        program_status="complete_numeric" if complete and result else "incomplete_numeric",
        program=result,
    )


def _gate(key, current, base, limits):
    """Combine the existing gate compiler's verdict with its retained source conditions."""
    source = base.get(key, {})
    limit = limits.get(source.get("m_LimitID")) if "source_mismatch" not in current["blocked"] else None
    return GateReview(
        limit_id=current.get("limit_id"),
        relation=current.get("relation"),
        blocked=current["blocked"],
        local=current.get("local", []),
        duplicates=current.get("duplicates", []),
        translated=current.get("access"),
        numeric_conditions=limit_fields(limit) if limit else {},
    )


def _contact_blockers(binding):
    """Describe limitations of a contact without replacing its source coordinates."""
    if binding is None:
        return ["contact_missing"]
    issues = []
    if not binding.complete:
        issues.append("contact_binding_unverified")
    if binding.flight != 0:
        issues.append("contact_movement_unverified")
    if binding.scene_kind != "public":
        issues.append("contact_scene_unverified")
    lifecycles = [place.lifecycle for place in binding.placements if place.lifecycle is not None]
    if any(place.lifecycle_order is not None and not place.lifecycle_order.confirmed for place in binding.placements):
        issues.append("client_actor_order_unverified")
    if any(place.source == "client_npc" for place in binding.placements):
        issues.append("client_actor_lifecycle")
    if any(place.source_error for place in binding.placements):
        issues.append("client_lifecycle_unresolved")
    if any(life.min_create_date or life.max_create_date for life in lifecycles):
        issues.append("client_actor_time_window")
    return issues


def _plan(
    key,
    catalog,
    row,
    review,
    contacts,
    groups,
    refs,
    incoming,
    parent_contacts,
    gate,
    event,
    giver_condition,
    client_catalog_ok,
):
    """Combine the existing dialogue verdict with separately prepared contact roles."""
    giver, delivery, primary = (contacts[name] for name, _, _ in _ROLES)
    exact = review["membership"] and review["report_speaker"]
    report_only = review["report_only"] and review["report_only_membership"]
    kind = "exact_target" if exact else "report_only" if report_only else "unverified"
    raw = refs.get(key, {})

    def gid(field):
        return int(raw.get(field, -1))

    giver_id = giver.actor_id if giver else None
    delivery_id = delivery.actor_id if delivery else None
    lines = DialogueGroups(
        accept=_group(gid("AceptDesc"), groups, giver_id),
        option=_group(gid("OptDesc"), groups, giver_id),
        report=_group(gid("ComitDesc"), groups, delivery_id),
    )
    auto, commit, trigger = (int(row[name]) for name in ("AutoAccept", "AutoComit", "AutoAcceptTrigerType"))
    acceptance = "automatic" if auto == 1 and giver is None else "manual" if auto == 0 and giver else "unverified"
    parents = []
    for parent, branches in sorted(incoming[key].items()):
        previous = point_fields(parent_contacts[parent], "Comit") if parent in parent_contacts else {}
        position = previous.get("position")
        parents.append(
            SpeechParent(
                mission_id=parent,
                client=catalog[parent][0],
                branches=sorted(branches),
                report_actor_id=previous.get("npc_id"),
                report_scene_id=previous.get("scene_id"),
                report_position=list(position) if position else None,
                report_flight=previous.get("flight"),
            )
        )
    ordinary = bool(review["ordinary_contact"] if exact else review["report_only_ordinary_contact"])
    lone = bool(review["lone_report_speaker"] if exact else review["report_only_lone_speaker"])
    local_event = (
        event is not None
        and event.local_dialogue_contract
        and event.program_status == "missing"
        and all(int(row[f"LogicID{i}"]) <= 0 for i in (1, 2))
    )
    resolved = {"target_absent"}
    if local_event:
        resolved.add("secondary_condition")
    blockers = [reason for reason in review["reasons"] if reason not in resolved]
    if not client_catalog_ok:
        blockers.append("client_placement_catalog_unverified")
    blockers.extend(_contact_blockers(delivery))
    if acceptance == "manual":
        blockers.extend(_contact_blockers(giver))
        if giver_condition:
            blockers.append(giver_condition)
        if trigger not in (0, 1):
            blockers.append("manual_trigger_unverified")
        if delivery is None or giver.scene_id != delivery.scene_id:
            blockers.append("contact_scene_transfer_required")
        elif giver.actor_id == delivery.actor_id and giver.position != delivery.position:
            blockers.append("moving_contact_required")
        if not (lines.accept.lone_addressed_actor and lines.option.lone_addressed_actor):
            blockers.append("giver_dialogue_unverified")
    elif acceptance == "automatic":
        if (
            len(parents) != 1
            or parents[0].client
            or parents[0].branches != ["NextMisID0"]
            or catalog[parents[0].mission_id][1] != {"NextMisID0": key}
            or trigger != 1
        ):
            blockers.append("automatic_handoff_unverified")
        if not lines.accept.hero_only:
            blockers.append("automatic_acceptance_dialogue_unverified")
    else:
        blockers.append("acceptance_unverified")
    source_contact = giver if acceptance == "manual" else delivery
    if parents and (
        source_contact is None or any(parent.report_scene_id != source_contact.scene_id for parent in parents)
    ):
        blockers.append("handoff_scene_unverified")
    if int(row["ScriptID"]) > 0 and "script_unconfirmed" not in blockers:
        blockers.append("script_unconfirmed")
    if kind == "unverified" or not ordinary or not lone:
        blockers.append("recipient_dialogue_unverified")
    if exact:
        blockers.extend(_contact_blockers(primary))
    if catalog[key][2][0] not in (2, 3, 5, 12):
        blockers.append("special_mission_family")
    if acceptance == "manual" and any(
        parent.client or parent.branches != ["NextMisID0"] or catalog[parent.mission_id][1] != {"NextMisID0": key}
        for parent in parents
    ):
        blockers.append("conditional_predecessor_unverified")
    if catalog[key][2][1] != 3:
        blockers.append("non_delivery_logic")
    if commit != 0:
        blockers.append("automatic_completion_unverified")
    if gate.blocked:
        blockers.extend(f"admission_{reason}" for reason in gate.blocked)
    if gate.relation not in ("same_parents", "no_parents"):
        blockers.append("admission_graph_unverified")
    if event is not None:
        if not event.local_dialogue_contract:
            blockers.append("event_contract_unverified")
        elif event.program_status != "missing":
            blockers.append("event_program_unreviewed")
    blockers = list(dict.fromkeys(blockers))
    return SpeechPlan(
        mission_id=key,
        mission_type=catalog[key][2][0],
        logic_type=catalog[key][2][1],
        logic_ids=[int(row[f"LogicID{i}"]) for i in range(3)],
        recipient_kind=kind,
        acceptance=acceptance,
        giver=giver,
        delivery=delivery,
        primary=primary,
        groups=lines,
        parents=parents,
        outgoing=catalog[key][1],
        auto_accept=auto,
        auto_commit=commit,
        accept_trigger=trigger,
        script_id=int(row["ScriptID"]) if int(row["ScriptID"]) > 0 else None,
        event=event,
        admission=gate,
        ordinary_recipient=ordinary,
        lone_recipient=lone,
        contact_source_confirmed=bool(exact or report_only),
        ready_to_bind=not blockers,
        blockers=blockers,
    )


def compile_speech_plans(root, apk, schema, ids):
    """Compile reusable roles and conditions with the existing numeric reviewers.

    Args:
        root: Mounted numeric resource tree.
        apk: Operator-selected offline numeric source for static actors and limits.
        schema: Matching numeric declarations.
        ids: Mission IDs from the authored speaking family.

    Returns:
        One complete or partial plan for every resolved server mission, and
        explicit refusals for IDs with absent or inconsistent source rows.
    """
    selected = sorted(set(ids))
    catalog = read_mission_links(root)
    valid = {key for key in selected if key in catalog and not catalog[key][0]}
    rejected = {str(key): "not_server_mission" for key in selected if key not in valid}
    table_names = ("MisBase", "MisLimit", "NpcAttr", "SceneNpc", "SceneClass", "MisEventTrigger", "MisBehavior")
    tables = load_tables(apk, schema, table_names)
    base, limits, old_attrs, static_rows, old_scenes, events, behaviors = (tables[name][0] for name in table_names)
    gates = build_records(apk, schema, root, valid, GatePolicy())
    raw_rows = read_mission_server_rows(root)
    reviews = review_contacts(root, valid, catalog=catalog)
    contacts, conflicts = _read_partitioned(valid, lambda keys: read_mission_contacts(root, keys))
    triggers, trigger_conflicts = _read_partitioned(
        valid, lambda keys: localized_rows(root, "MisBase", keys, ("AutoAcceptTrigerType",))
    )
    refs, ref_conflicts = _read_partitioned(
        valid,
        lambda keys: localized_rows(
            root, "MisDictionary", keys, ("AceptDesc", "ComitDesc", "OptDesc"), canonical_integers=True
        ),
    )
    unavailable = conflicts | trigger_conflicts | ref_conflicts
    rejected.update({str(key): "localized_contact_or_group_conflict" for key in unavailable})
    valid -= unavailable
    fields = {key: raw_rows[key] | contacts[key] | triggers[key] for key in valid}
    points = {
        key: {role: point_fields(contacts[key], prefix, suffix) for role, prefix, suffix in _ROLES} for key in valid
    }
    group_ids = {int(value) for key in valid for value in refs[key].values() if int(value) > 0}
    groups = dialogue_line_groups(root, group_ids)
    memberships = {}
    for role, _, _ in _ROLES:
        candidates = {key: (points[key][role]["npc_id"],) for key in valid if points[key][role]["npc_id"] > 0}

        def read_members(keys):
            confirmed = dialogue_membership(root, {key: candidates[key] for key in keys})
            return {key: key in confirmed for key in keys}

        memberships[role], _ = _read_partitioned(candidates.keys(), read_members)
    actor_ids = {p["npc_id"] for roles in points.values() for p in roles.values() if p["npc_id"] > 0}
    attrs, _ = _read_partitioned(
        actor_ids, lambda keys: localized_rows(root, "NpcAttr", keys, _ACTOR_FIELDS, optional=True)
    )
    actors = {key: _actor(key, attrs, old_attrs) for key in actor_ids}
    static = source_placements(static_rows, actor_ids)
    client = defaultdict(list)
    directory = root / "UpdateResPackage/ResData"
    client_catalog_ok = {p.parent for p in directory.glob("*/Table/ClientNpc_JD.txt")} == {
        p.parent for p in directory.glob("*/Table/MisBase_JD.txt")
    }
    try:
        if client_catalog_ok:
            for key, row in sorted(localized_rows(root, "ClientNpc", None, _CLIENT_FIELDS).items()):
                client[int(row["DataID"]), int(row["SceneID"])].append((key, row))
    except ValueError:
        client_catalog_ok = False
    scene_ids = {p["scene_id"] for roles in points.values() for p in roles.values() if p["scene_id"] > 0}
    current_scenes, _ = _read_partitioned(
        scene_ids, lambda keys: localized_rows(root, "SceneClass", keys, (*COMMON_SCENE, "IsBanDamage"), optional=True)
    )
    scenes = {key: scene_evidence(old_scenes.get(key), current_scenes.get(key)) for key in scene_ids}
    self_events = {key for key in valid if int(fields[key]["EventTriggerID"]) == key}

    def events_review(keys):
        rejected = review_dialogue_events(root, catalog, fields, keys)
        return {key: key not in rejected for key in keys}

    checked_events, _ = _read_partitioned(self_events, events_review)
    approved = {key for key, accepted in checked_events.items() if accepted}
    incoming = predecessor_links(catalog, set(catalog))
    parent_ids = {parent for key in valid for parent in incoming[key]}
    parent_contacts, _ = _read_partitioned(parent_ids, lambda keys: read_mission_contacts(root, keys))
    manual_contacts = {
        key: tuple(dict.fromkeys((points[key]["giver"]["npc_id"], points[key]["delivery"]["npc_id"])))
        for key in valid
        if fields[key]["AutoAccept"] == "0"
        and points[key]["giver"]["npc_id"] > 0
        and points[key]["delivery"]["npc_id"] > 0
    }

    def ordinary_giver(keys):
        rejected = additional_conversation_checks(root, catalog, {key: manual_contacts[key] for key in keys})
        return {key: rejected.get(key) for key in keys}

    giver_checks, _ = _read_partitioned(manual_contacts.keys(), ordinary_giver)
    plans = []
    for key in sorted(valid):
        role_contacts = {
            role: _binding(points[key][role], memberships[role].get(key, False), actors, static, client, scenes)
            for role, _, _ in _ROLES
        }
        for role, binding in role_contacts.items():
            if binding is None:
                continue
            for placement in binding.placements:
                if placement.lifecycle is not None:
                    placement.lifecycle_order = _lifecycle_order(placement.lifecycle, key, role, catalog, incoming)
        gate = _gate(key, gates[key], base, limits)
        event = _event(
            int(fields[key]["EventTriggerID"]),
            key in approved,
            {} if "source_mismatch" in gate.blocked else events,
            behaviors,
        )
        plans.append(
            _plan(
                key,
                catalog,
                fields[key],
                reviews[key],
                role_contacts,
                groups,
                refs,
                incoming,
                parent_contacts,
                gate,
                event,
                giver_checks.get(key, "giver_ordinary_unverified"),
                client_catalog_ok,
            )
        )
    return SpeechArtifact(
        schema_digest=hashlib.sha256(schema.encode()).hexdigest(), selected_ids=selected, plans=plans, rejected=rejected
    )


def load_speech_plans(root, apk, schema, path, *, expected_ids=None):
    """Replay every numeric source and reject any stale or altered preparation artifact."""
    artifact = SpeechArtifact.model_validate(read_json_profile(Path(path)))
    if expected_ids is not None and set(expected_ids) != set(artifact.selected_ids):
        raise ValueError("Unexpected speaking plan selection")
    current = compile_speech_plans(root, apk, schema, artifact.selected_ids)
    if current != artifact:
        raise ValueError("Speech plan does not match the mounted numeric source")
    return current


def main():
    """Export or independently verify typed speaking plans from the authored frontier."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--batch-report", type=Path, help="Batch JSON with pending speaking missions")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    schema = args.schema.read_text(encoding="utf-8-sig")
    ids = (
        {int(key) for key, row in read_json_profile(args.batch_report)["pending"].items() if row["goal"] == "speak"}
        if args.batch_report
        else None
    )
    if args.output:
        if ids is None:
            parser.error("--output requires --batch-report")
        artifact = compile_speech_plans(args.root, args.apk, schema, ids)
        args.output.write_text(artifact.model_dump_json(indent=2) + "\n", encoding="utf-8")
    else:
        artifact = load_speech_plans(args.root, args.apk, schema, args.verify, expected_ids=ids)
    print(
        f"plans={len(artifact.plans)} confirmed={len(artifact.confirmed_contacts())} "
        f"ready_to_bind={sum(p.ready_to_bind for p in artifact.plans)} rejected={len(artifact.rejected)}"
    )


if __name__ == "__main__":
    main()
