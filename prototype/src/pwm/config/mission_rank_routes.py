"""Prepare cultivation milestone routes while retaining their earned-state requirements."""

import csv
import math

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_cultivation import cultivation_fact_met, read_trial_rank, resolve_cultivation
from pwm.config.mission_dialogues import additional_conversation_checks, dialogue_line_groups, dialogue_membership
from pwm.config.profile_fields import Distance, Id, IdKey
from pwm.config.quests import MissionId


class TrialRankBinding(Model):
    """Explicitly select one mounted rank for a configured advancement trial."""

    mission_id: MissionId
    rank_id: Id


class RankRoutePolicy(Model):
    """Authorize an interpretation of a stationary rank report for offline preparation."""

    direct_npc_reports: bool = False
    trial_binding: TrialRankBinding | None = None
    released_reports: dict[IdKey, Distance] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_trial_for_releases(self):
        """Require an explicit trial selector and positive report IDs for each approved release."""
        if self.released_reports and (
            not self.direct_npc_reports
            or self.trial_binding is None
            or any(int(key) > 8191 for key in self.released_reports)
        ):
            raise ValueError("Rank report release requires a trial binding and supported mission IDs")
        return self


def resolve_trial_rank(root, policy, trial, target, missions):
    """Bind only a configured, executable advancement trial to the matching mounted rank.

    Args:
        root: Mounted numeric resource directory.
        policy: Local rank route policy with the explicit rank selector.
        trial: Configured advancement mission ID, if any.
        target: Configured cultivation level awarded by the trial.
        missions: Parsed mission profiles indexed by mission ID.
    Returns:
        Verified mounted rank evidence, or None without a local selector.
    Raises:
        ValueError: The requested binding or trial route does not match the mounted evidence.
    """
    binding = policy.trial_binding
    if binding is None:
        return None
    if binding.mission_id != trial or trial not in missions:
        raise ValueError("Rank binding must select the configured cultivation advancement mission")
    rank = read_trial_rank(root, mission_id=trial, target_level=target, rank_id=binding.rank_id)
    mission = missions[trial]
    copy = mission.copy_scene
    if copy is None or not (copy.events or copy.defeat_targets):
        raise ValueError("Rank binding needs a configured playable trial")
    minimum = max(copy.min_level, mission.access.min_level if mission.access else 1)
    if minimum < rank["min_role_level"]:
        raise ValueError("Rank trial must enforce the mounted role level")
    restrictions = [copy.allowed_professions, mission.start_professions]
    if mission.access:
        restrictions.append(mission.access.professions)
    if mission.client_accept:
        restrictions.append(mission.client_accept.allowed_professions)
    restricted = [set(jobs) for jobs in restrictions if jobs]
    professions = set.intersection(*restricted) if restricted else set()
    if restricted and not professions:
        raise ValueError("Configured rank trial has no common admitted profession")
    return rank | {"trial_min_role_level": minimum, "trial_professions": sorted(professions)}


def rank_contacts(row):
    """Keep the three catalog contacts, including their declared movement hints."""
    contacts = {}
    for label, prefix, suffix in (("acceptance", "Acept", ""), ("target", "Tar", "0"), ("report", "Comit", "")):
        position = [float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"]
        if not all(map(math.isfinite, position)):
            raise ValueError("Invalid rank objective position")
        flight = f"{prefix}PosIsFly{suffix}" if suffix else f"{prefix}IsFly"
        contacts[label] = {
            "scene_id": int(row[f"{prefix}NpcSceneID{suffix}"]),
            "npc_id": int(row[f"{prefix}NpcDataID{suffix}"]),
            "position": position,
            "flight": int(row[flight]),
        }
    return contacts


def rank_report_shape(pair, row, contacts):
    """Recognize the stationary manual rank-report source without inferring admission."""
    accept = contacts["acceptance"]
    return (
        pair == (1, 13)
        and row["LogicID0"] == "999"
        and (row["AutoAccept"], row["AutoComit"], row["AutoAcceptTrigerType"]) == ("0", "0", "1")
        and all(row[field] in ("-1", "0") for field in ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2"))
        and accept == contacts["target"] == contacts["report"]
        and accept["scene_id"] > 0
        and accept["npc_id"] > 0
        and accept["flight"] in (0, 1)
        and all(value != -1 for value in accept["position"])
        and accept["position"] != [0, 0, 0]
    )


def _dialogue_evidence(root, contacts):
    """Verify exact contact speakers and effect-free nonempty numeric dialogue groups."""
    if not contacts:
        return set()
    directory = root / "UpdateResPackage/ResData"
    paths = sorted(directory.glob("*/Table/MisDialog_JD.txt"))
    languages = {p.parent for p in directory.glob("*/Table/MisBase_JD.txt")}
    if not languages or {p.parent for p in paths} != languages:
        return set()
    columns = ("AceptDesc", "ComitDesc", "OptDesc")
    refs = localized_rows(root, "MisDictionary", contacts.keys(), columns, canonical_integers=True)
    groups = dialogue_line_groups(
        root, {int(value) for row in refs.values() for value in row.values() if int(value) > 0}
    )
    ids = {line[0] for lines in groups.values() for line in lines}
    effects = (
        localized_rows(
            root,
            "MisDialog",
            ids,
            ("CameraType", "LifeTime", "SoundID", "EffectID", "AnimID", "IsBlank"),
            canonical_integers=True,
        )
        if ids
        else {}
    )
    valid = {
        key
        for key, row in effects.items()
        if int(row["CameraType"]) in (0, 1)
        and int(row["LifeTime"]) >= 0
        and row["IsBlank"] == "0"
        and all(row[field] in ("-1", "0") for field in ("SoundID", "EffectID", "AnimID"))
    }
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
            if not {"Id", "Content"} <= set(reader.fieldnames or ()):
                return set()
            valid.intersection_update(
                int(row["Id"])
                for row in reader
                if (row["Id"] or "").isdecimal() and (row["Content"] or "").strip() not in ("", "-1", "0")
            )
    return {
        key
        for key, npcs in contacts.items()
        if all(
            (lines := groups.get(int(refs[key][column])))
            and all(line[0] in valid and tuple(line[1:]) in {(0, npcs[0]), (1, -1)} for line in lines)
            for column in columns
        )
    }


def prepare_rank_routes(
    *,
    policy,
    bindings,
    catalog,
    rows,
    placements,
    dialogue_members,
    dialogue_verified,
    ordinary_rejections,
    admissions,
    configured,
):
    """Describe reviewed future rank claims and retain every independent blocker.

    Args:
        policy: Local authorization for preparing the stationary report family.
        bindings: Verified rank and lineage requirements by mission ID.
        catalog: Mounted mission links.
        rows: Numeric objective and trigger rows.
        placements: Localized numeric contacts.
        dialogue_members: Missions listed by the exact actor in all locales.
        dialogue_verified: Missions with matching effect-free dialogue and counter.
        ordinary_rejections: Existing ordinary actor or conversation refusals.
        admissions: Independently reviewed numeric mission limits.
        configured: Server missions already present in the profile.

    Returns:
        Prepared rank route descriptions and unresolved reasons for every binding.
    """
    incoming = predecessor_links(catalog, bindings.keys())
    result = {}
    for key, binding in sorted(bindings.items()):
        row, pair = rows.get(key, {}), catalog.get(key, (True, {}, None))[2]
        contacts = rank_contacts(placements[key]) if key in placements else {}
        parent = binding.get("parent")
        direct = (
            parent in catalog
            and not catalog[parent][0]
            and incoming[key] == {parent: ["NextMisID0"]}
            and catalog[parent][1] == {"NextMisID0": key}
        )
        blocked = {"cultivation_state_unavailable"}
        if binding.get("status") != "ready":
            blocked.add(binding.get("reason", "rank_unverified"))
        if not direct:
            blocked.add("unverified_direct_parent")
        if parent not in configured:
            blocked.add("pending_parent")
        shape = bool(
            key in catalog and not catalog[key][0] and contacts and row and rank_report_shape(pair, row, contacts)
        )
        if not shape:
            blocked.add("unverified_rank_report_shape")
        if not policy.direct_npc_reports:
            blocked.add("unapproved_rank_report")
        if key not in dialogue_members:
            blocked.add("npc_membership_unverified")
        if key not in dialogue_verified:
            blocked.add("unverified_rank_dialogue")
        if reason := ordinary_rejections.get(key):
            blocked.add(reason)
        if any(contact["flight"] == 1 for contact in contacts.values()):
            blocked.add("flight_required")
        elif any(contact["flight"] != 0 for contact in contacts.values()):
            blocked.add("movement_unverified")
        admission = admissions.get(key, {"verified": False, "blocked": []})
        if not admission["verified"]:
            blocked.add("admission_unverified")
        blocked.update(f"admission_{reason}" for reason in admission["blocked"])
        if direct and admission.get("any_of") and admission["any_of"] != [parent]:
            blocked.add("admission_parent_mismatch")
        levels = (binding.get("min_role_level"), admission.get("min_level"))
        minimum = max(levels) if all(type(level) is int and level > 0 for level in levels) else None
        if minimum is None:
            blocked.add("role_level_unverified")
        prepared = (
            policy.direct_npc_reports
            and binding.get("status") == "ready"
            and direct
            and shape
            and key in dialogue_members
            and key in dialogue_verified
        )
        result[key] = {
            "binding": binding,
            "parent": parent,
            "parent_configured": parent in configured,
            "parent_links": incoming[key],
            "direct_parent": direct,
            "type_pair": list(pair) if pair else None,
            "automatic": {
                name: int(row[field])
                for name, field in (
                    ("accept", "AutoAccept"),
                    ("commit", "AutoComit"),
                    ("trigger", "AutoAcceptTrigerType"),
                )
                if field in row
            },
            "contacts": contacts,
            "admission": admission,
            "bonus_id": int(row["BonusID"]) if "BonusID" in row else None,
            "can_abandon": int(row["IsCanAbandon"]) == 1 if row.get("IsCanAbandon") in ("0", "1") else None,
            "required_role_level": minimum,
            "author_mode": "direct_npc_rank_report" if prepared else None,
            "author_source": "quest-progression-routes.toml" if prepared else None,
            "blocked": sorted(blocked),
            "runtime_ready": False,
            "reward_ready": False,
        }
    return result


def read_rank_routes(root, ids, *, policy, admissions, configured, catalog=None, fallback=None):
    """Read mounted rank and contact evidence for the diagnostic route preparation."""
    ids = set(ids)
    if not ids:
        return {}
    catalog = read_mission_links(root) if catalog is None else catalog
    bindings = resolve_cultivation(root, ids, catalog=catalog, fallback=fallback)
    references = ids & catalog.keys()
    rows = read_mission_server_rows(root)
    triggers = localized_rows(root, "MisBase", references, ("AutoAcceptTrigerType",))
    rows = {key: rows[key] | triggers[key] for key in references}
    placements = read_mission_contacts(root, references)
    secondary = tuple(
        f"Tar{field}{index}" for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ") for index in (1, 2)
    )
    hints = localized_rows(root, "MisDictionary", references, (*secondary, "TarPosIsFly1", "TarPosIsFly2"))
    counts = progress_counts(root, references)
    candidates = {
        key: (int(placements[key]["ComitNpcDataID"]),)
        for key in references
        if rank_report_shape(catalog[key][2], rows[key], rank_contacts(placements[key]))
        and counts.get(key) == [1]
        and all(hints[key][field] == "-1" for field in secondary)
        and all(hints[key][field] == "0" for field in ("TarPosIsFly1", "TarPosIsFly2"))
    }
    members = dialogue_membership(root, candidates)
    dialogues = _dialogue_evidence(root, {key: candidates[key] for key in members})
    rejected = additional_conversation_checks(root, catalog, {key: candidates[key] for key in members})
    return prepare_rank_routes(
        policy=policy,
        bindings=bindings,
        catalog=catalog,
        rows=rows,
        placements=placements,
        dialogue_members=members,
        dialogue_verified=dialogues,
        ordinary_rejections=rejected,
        admissions=admissions,
        configured=configured,
    )


def rank_requirements_met(route, *, role_level, rank_id, camp, cultivation_level, turned_in):
    """Check only verified numeric rank and admission facts, without claiming a reward.

    The caller must independently verify a live rank source and the actual
    physical NPC interaction. Unknown conditions, including active exclusions,
    need their own authoritative facts before a report can be permitted.

    Args:
        route: Prepared rank route with verified admission conditions.
        role_level: Saved cumulative role level.
        rank_id: Earned cultivation rank ID.
        camp: Earned rank lineage.
        cultivation_level: Saved cultivation stage value.
        turned_in: Actual turned-in predecessor mission IDs.

    Returns:
        Whether the currently known numeric requirements are all satisfied.
    """
    admission = route.get("admission", {})
    minimum = route.get("required_role_level")
    return (
        route.get("author_mode") == "direct_npc_rank_report"
        and route.get("parent_configured")
        and admission.get("verified")
        and not admission.get("blocked")
        and not admission.get("excluded")
        and not admission.get("professions")
        and "admission_parent_mismatch" not in route.get("blocked", ())
        and type(role_level) is int
        and type(minimum) is int
        and role_level >= minimum
        and route.get("parent") in turned_in
        and all(key in turned_in for key in admission.get("all_of", ()))
        and (not admission.get("any_of") or any(key in turned_in for key in admission["any_of"]))
        and cultivation_fact_met(route["binding"], rank_id=rank_id, camp=camp, level=cultivation_level)
    )
