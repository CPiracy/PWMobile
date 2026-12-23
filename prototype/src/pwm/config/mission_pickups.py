"""Bind client-only collection steps to mounted pickup objects."""

import math
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import Field

from pwm.config.base import Model
from pwm.config.mission_catalog import (
    localized_rows,
    progress_counts,
    read_mission_links,
    unconditional_predecessors,
)
from pwm.config.profile_fields import Id
from pwm.config.quests import DistinctIds

_MISSION_FIELDS = (
    "MisType",
    "LogicType",
    "IsClientMis",
    "LogicID0",
    "LogicID1",
    "LogicID2",
    "ScriptID",
    "EventTriggerID",
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
)
_TARGET_FIELDS = tuple(
    f"Tar{field}{index}"
    for index in range(3)
    for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ", "PosIsFly")
)
_OBJECT_FIELDS = (
    "SceneID",
    "TriggerId",
    "TriggerMisId",
    "Index",
    "PickUpTime",
    "PickUpRadius",
    "PosX",
    "PosY",
    "PosZ",
    "FlyState",
    "IsAutoLife",
    "AutoLifeTime",
    "ActionId",
    "MissionID",
    "QiYuTargetID",
)


class PickupAction(Model):
    """Use a server-timed local action for an explicitly reviewed object group."""

    action_id: Literal[20]
    object_ids: Annotated[DistinctIds, Field(min_length=1)]
    default_effect_id: Id | None = None


def pickup_prerequisite(mission_id, counts, mission, placement, objects, *, action=None, automatic=False):
    """Match explicit target counts to distinct mounted pickup groups.

    Multi-target steps bind each target coordinate to exactly one Index group.
    A single target with a single Index may reference a nearby member of its
    collection group; require this anchor to lie inside that object's mounted
    pickup radius. Never synthesize a replacement object or a respawn.

    Args:
        mission_id: Client-only pickup mission ID.
        counts: Explicit count required for each target in mounted target order.
        mission: Validated numeric mission source fields.
        placement: Validated mounted target coordinates and scene references.
        objects: Numeric PickItems records associated with this mission.
        action: Explicit local timed action and its exact mounted object IDs.
        automatic: Whether an unconditional server predecessor was verified.

    Returns:
        The server pickup prerequisite for the following mission.

    Raises:
        ValueError: Mission, target, group or object data are unsupported,
            ambiguous or insufficient for the requested distinct counts.
    """
    if (
        int(mission["IsClientMis"]) != 1
        or int(mission["MisType"]) <= 0
        or int(mission["LogicType"]) != 9
        or any(int(mission[field]) > 0 for field in ("ScriptID", "EventTriggerID"))
        or int(mission["AutoAccept"]) != int(automatic)
        or int(mission["AutoAcceptTrigerType"]) not in ((1,) if automatic else (0, 1))
        or int(mission["AutoComit"]) not in (0, 1)
        or [int(mission[f"LogicID{index}"]) > 0 for index in range(3)] != [index < len(counts) for index in range(3)]
    ):
        raise ValueError(f"Unsupported client-only pickup mission {mission_id}")

    anchors = []
    scenes = set()
    for index in range(3):
        scene = int(placement[f"TarNpcSceneID{index}"])
        npc = int(placement[f"TarNpcDataID{index}"])
        point = tuple(float(placement[f"TarPos{axis}{index}"]) for axis in "XYZ")
        flying = int(placement[f"TarPosIsFly{index}"])
        if index < len(counts):
            if scene <= 0 or npc > 0 or flying or not all(map(math.isfinite, point)) or point == (-1.0, -1.0, -1.0):
                raise ValueError(f"Invalid pickup target {index} for mission {mission_id}")
            anchors.append(point)
            scenes.add(scene)
        elif scene > 0 or npc > 0 or any(value != -1.0 for value in point) or flying:
            raise ValueError(f"Unexpected pickup target {index} for mission {mission_id}")
    if len(scenes) != 1:
        raise ValueError(f"Pickup mission {mission_id} requires one target scene")
    (scene_class,) = scenes

    if action is not None and set(action.object_ids) != objects.keys():
        raise ValueError(f"Local pickup action does not match the objects for mission {mission_id}")
    if action is not None and any(
        int(row["IsAutoLife"]) not in (0, 1)
        or (int(row["IsAutoLife"]) == 1 and not 0 < float(row["AutoLifeTime"]) < math.inf)
        for row in objects.values()
    ):
        raise ValueError(f"Local pickup action has an invalid respawn setting for mission {mission_id}")
    groups = defaultdict(list)
    for object_id, row in sorted(objects.items()):
        index = int(row["Index"])
        position = [float(row[f"Pos{axis}"]) for axis in "XYZ"]
        radius = float(row["PickUpRadius"])
        seconds = float(row["PickUpTime"])
        action_id = int(row["ActionId"])
        valid_action = action_id <= 0 if action is None else action_id == action.action_id and seconds == 2
        if (
            object_id <= 0
            or index < 0
            or int(row["MissionID"]) != mission_id
            or int(row["SceneID"]) != scene_class
            or any(int(row[field]) > 0 for field in ("TriggerId", "TriggerMisId", "QiYuTargetID"))
            or not valid_action
            or int(row["FlyState"]) != 0
            or not all(map(math.isfinite, position))
            or position == [-1.0, -1.0, -1.0]
            or not math.isfinite(radius)
            or radius <= 0
            or not math.isfinite(seconds)
            or seconds <= 0
        ):
            raise ValueError(f"Invalid pickup object {object_id} for mission {mission_id}")
        entry = {"object_id": object_id, "position": position, "radius": radius, "seconds": seconds}
        if action is not None:
            entry["local_action_id"] = action.action_id
        groups[index].append(entry)
    if len(groups) != len(anchors):
        raise ValueError(f"Missing or ambiguous pickup Index groups for mission {mission_id}")

    targets = []
    used = set()
    for anchor, count in zip(anchors, counts, strict=True):
        matches = [
            index
            for index, group in groups.items()
            if any(
                tuple(item["position"]) == anchor
                or (len(anchors) == 1 and math.dist(item["position"], anchor) <= item["radius"])
                for item in group
            )
        ]
        if len(matches) != 1 or matches[0] in used:
            raise ValueError(f"Ambiguous pickup target at {anchor} for mission {mission_id}")
        (index,) = matches
        used.add(index)
        group = groups[index]
        if count > len(group):
            raise ValueError(f"Insufficient distinct pickup objects for mission {mission_id}, Index {index}")
        targets.append({"count": count, "objects": group})
    return {"pickup_mission_id": mission_id, "scene_class": scene_class, "targets": targets}


def load_pickup_prerequisites(root, counts, *, actions=None, predecessors=None):
    """Load explicitly approved pickup targets from every available table version.

    Use matching displayed totals from the mounted dictionaries. Local
    counts may only fill missing totals. Some catalogs omit
    PickItems in individual languages; verify every version actually supplied.
    An automatic pickup must have the explicitly selected server predecessor
    and no alternative incoming branch in the mounted mission links.

    Args:
        root: Mounted numeric catalog root.
        counts: Mapping from positive pickup mission IDs to 'cdn' or explicit
            fallback counts in mounted target order.
        actions: Explicit per-mission local actions with their exact object IDs.
        predecessors: Approved automatic pickup mission IDs mapped to their
            unique unconditional server predecessor IDs.

    Returns:
        Server prerequisite dictionaries indexed by pickup mission ID.

    Raises:
        ValueError: Counts, localized records or target-to-object bindings are
            missing, invalid, inconsistent or ambiguous.
    """
    if any(
        type(key) is not int
        or key <= 0
        or (
            values != "cdn"
            and (
                not isinstance(values, (tuple, list))
                or not 1 <= len(values) <= 3
                or any(type(count) is not int or count <= 0 for count in values)
            )
        )
        for key, values in counts.items()
    ):
        raise ValueError("Pickup approval requires positive mission IDs and explicit positive target counts")
    actions = {key: PickupAction.model_validate(value) for key, value in (actions or {}).items()}
    if actions.keys() - counts.keys():
        raise ValueError("A local pickup action requires a selected pickup mission")
    predecessors = predecessors or {}
    if any(
        type(key) is not int or key not in counts or type(parent) is not int or parent <= 0
        for key, parent in predecessors.items()
    ):
        raise ValueError("An automatic pickup requires a selected mission and a positive server predecessor")
    if predecessors:
        incoming = unconditional_predecessors(read_mission_links(root), predecessors, "automatic pickup")
        if any(incoming[key] != [parent] for key, parent in predecessors.items()):
            raise ValueError("An automatic pickup requires its unique mounted server predecessor")
    if not counts:
        return {}

    ids = set(counts)
    directory = root / "UpdateResPackage/ResData"
    languages = {path.parent.parent for path in directory.glob("*/Table/MisBase_JD.txt")}
    placements = {path.parent.parent for path in directory.glob("*/Table/MisDictionary_JD.txt")}
    pickup_languages = {path.parent.parent for path in directory.glob("*/Table/PickItems_JD.txt")}
    if not languages or placements != languages or not pickup_languages or pickup_languages - languages:
        raise ValueError("Missing or inconsistent pickup catalog languages")
    missions = localized_rows(root, "MisBase", ids, _MISSION_FIELDS, canonical_integers=True)
    targets = localized_rows(root, "MisDictionary", ids, _TARGET_FIELDS)
    mounted = progress_counts(root, ids)
    required = {}
    for key, fallback in counts.items():
        if key in mounted and (not mounted[key] or (fallback != "cdn" and list(fallback) != mounted[key])):
            raise ValueError(f"Conflicting pickup counter for mission {key}")
        if (fallback == "cdn" or key in actions) and key not in mounted:
            raise ValueError(f"Missing pickup counter for mission {key}")
        required[key] = mounted.get(key, fallback)
    rows = localized_rows(root, "PickItems", None, _OBJECT_FIELDS)
    if actions:
        markers = {
            object_id: action.default_effect_id for action in actions.values() for object_id in action.object_ids
        }
        presentation = localized_rows(
            root, "PickItems", markers.keys(), ("EffectId", "SoundId", "DefaultEffectId", "DelayDestoryTime")
        )
        if any(
            any(int(row[field]) > 0 for field in ("EffectId", "SoundId"))
            or not -math.inf < float(row["DelayDestoryTime"]) <= 0
            for row in presentation.values()
        ):
            raise ValueError("A local pickup action must not omit effects, sounds or delayed destruction")
        if any(
            (
                int(row["DefaultEffectId"]) != markers[key]
                if markers[key] is not None
                else int(row["DefaultEffectId"]) > 0
            )
            for key, row in presentation.items()
        ):
            raise ValueError("A local pickup action requires its exact mounted passive effect")
        marked = {key for key, marker in markers.items() if marker is not None}
        if marked:
            offsets = localized_rows(root, "PickItems", marked, ("DefaultEffectYPos",))
            if any(float(row["DefaultEffectYPos"]) != 0 for row in offsets.values()):
                raise ValueError("A local pickup action requires a passive effect without a vertical offset")
    objects = {key: {} for key in ids}
    for object_id, row in rows.items():
        for key in ids.intersection((int(row["MissionID"]), int(row["TriggerMisId"]))):
            objects[key][object_id] = row
    return {
        key: pickup_prerequisite(
            key,
            required[key],
            missions[key],
            targets[key],
            objects[key],
            action=actions.get(key),
            automatic=key in predecessors,
        )
        for key in sorted(ids)
    }
