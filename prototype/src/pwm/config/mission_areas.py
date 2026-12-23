"""Bind numeric client area prerequisites to exact mounted server routes."""

import csv
import math
from collections import defaultdict

from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
)
from pwm.config.mission_dialogues import dialogue_membership

_CONTACT_FIELDS = ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
_MISSING_CONTACT = (-1, -1, -1, -1, -1)
_TARGET_FIELDS = tuple(f"Tar{field}{index}" for index in range(3) for field in (*_CONTACT_FIELDS, "PosIsFly"))
_MISSION_FIELDS = (
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
    "ScriptID",
    "EventTriggerID",
    "LogicID0",
    "LogicID1",
    "LogicID2",
)
_ACTION_FIELDS = (
    "UsableItemID",
    "UnhideNpcDataID",
    "IsAutoSearch",
    "AutoBattleAfterSearch",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
)

_NUMERIC_ACTION_FIELDS = {
    "ItemDataID": -1,
    "ItemCount": 0,
    "IsDelAbandon": 0,
    "TarIndex": -1,
    "FlyState": 0,
    "ActionIdPlayer": 142,
    "ActionIdNpc": 142,
    "EffectIdPlayer": -1,
    "EffectIdNpc": -1,
    "SoundIndex": -1,
    "PaoNpcLastTime": 0,
    "CameraRockId": -1,
    "WorldDarkId": -1,
    "ActionId": -1,
    "EffectId": -1,
    "EffectYPos": 0,
    "SoundId": -1,
}
_ACTION_TARGET_FIELDS = ("TarSceneID", "TarPosX", "TarPosY", "TarPosZ", "TarPosRadius", "ActionTime")


def _mounted_actions(root, logic_ids):
    """Load supported mounted interaction definitions in every available locale.

    Balloon text fields must be empty and are checked separately from numeric data.

    Args:
        root: Mounted numeric resource directory.
        logic_ids: Logic references of the selected client steps.

    Returns:
        Numeric action rows indexed by LogicID.

    Raises:
        ValueError: A numeric row or unsupported extra presentation is inconsistent.
    """
    actions = localized_rows(root, "MisAction", logic_ids, (*_ACTION_TARGET_FIELDS, *_NUMERIC_ACTION_FIELDS))
    for path in sorted((root / "UpdateResPackage/ResData").glob("*/Table/MisAction_JD.txt")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            if any((reader.fieldnames or []).count(field) != 1 for field in ("Id", "PaoPlayer", "PaoNpc")):
                raise ValueError(f"Missing mounted action presentation fields in {path}")
            for row in reader:
                key = row.get("Id") or ""
                if key.isdecimal() and int(key) in logic_ids and (row["PaoPlayer"] != "" or row["PaoNpc"] != ""):
                    raise ValueError(f"Unsupported mounted action presentation for LogicID {key}")
    return actions


def _action_areas(step, row, scene, points, actions):
    """Match every numeric area objective to its explicit mounted interaction.

    Args:
        step: Client mission identifier for diagnostics.
        row: Mounted mission logic references.
        scene: Verified public objective scene.
        points: Ordered, independently verified mission dictionary coordinates.
        actions: Identical mounted interaction rows indexed by LogicID.

    Returns:
        Ordered area settings with source radius and duration.

    Raises:
        ValueError: A position, duration, interaction or side effect is unsupported.
    """
    result = []
    for index, point in enumerate(points):
        logic_id = int(row[f"LogicID{index}"])
        error = f"Incompatible mounted area action {logic_id} for mission {step}"
        action = actions[logic_id]
        try:
            scene_id = int(action["TarSceneID"])
            position = tuple(float(action[f"TarPos{axis}"]) for axis in "XYZ")
            radius = float(action["TarPosRadius"])
            seconds = int(action["ActionTime"])
            supported = all(float(action[field]) == value for field, value in _NUMERIC_ACTION_FIELDS.items())
        except (ValueError, OverflowError):
            raise ValueError(error) from None
        if (
            scene_id != scene
            or position != point
            or not supported
            or not math.isfinite(radius)
            or radius <= 0
            or not 0 <= seconds < 2**31
        ):
            raise ValueError(error)
        result.append(dict(position=list(position), radius=radius, seconds=seconds))
    return result


def _contact(row, prefix, suffix=""):
    """Return a numeric scene, actor and position for a mounted contact.

    Args:
        row: Mounted mission placement fields.
        prefix: Contact field prefix.
        suffix: Objective index for a target, or an empty string.

    Returns:
        Scene ID, actor ID and three-dimensional position.
    """
    return (
        int(row[f"{prefix}NpcSceneID{suffix}"]),
        int(row[f"{prefix}NpcDataID{suffix}"]),
        *(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
    )


def _npc_contact(contact):
    """Check that a mounted NPC contact has an explicit supported coordinate hint.

    Args:
        contact: Numeric scene, actor and position tuple.

    Returns:
        Whether the contact identifies an NPC and finite authored position.
    """
    scene, actor, *point = contact
    return scene > 0 and actor > 0 and all(math.isfinite(value) and value != -1 for value in point)


def _client_points(step, row, targets, counters):
    """Bind the contiguous mounted client logic slots to distinct walking areas.

    Args:
        step: Client-only interaction mission ID.
        row: Validated numeric mission source fields.
        targets: All mounted target and action fields of the client mission.
        counters: Mounted objective counts.

    Returns:
        The single scene and exact positions in objective order.

    Raises:
        ValueError: A target, count, logic slot or extra action is incompatible.
    """
    active = [int(row[f"LogicID{index}"]) > 0 for index in range(3)]
    count = sum(active)
    if (
        not count
        or active != [index < count for index in range(3)]
        or counters.get(step) != [1] * count
        or any(int(targets[field]) > 0 for field in _ACTION_FIELDS)
    ):
        raise ValueError(f"Unsupported mounted area objectives for mission {step}")
    points, scenes = [], set()
    for index in range(3):
        target = _contact(targets, "Tar", str(index))
        flying = int(targets[f"TarPosIsFly{index}"])
        if index < count:
            scene, actor, *point = target
            if scene <= 0 or actor != -1 or flying or not all(math.isfinite(p) and p != -1 for p in point):
                raise ValueError(f"Invalid mounted area target {index} for mission {step}")
            points.append(tuple(point))
            scenes.add(scene)
        elif target != _MISSING_CONTACT or flying:
            raise ValueError(f"Unexpected mounted area target {index} for mission {step}")
    if len(scenes) != 1 or len(set(points)) != count:
        raise ValueError(f"Ambiguous mounted area positions for mission {step}")
    return next(iter(scenes)), points


def _route_contacts(parent, step, child, rows, placements):
    """Require exact handoffs between the reporting and receiving NPCs.

    Args:
        parent: Server predecessor mission ID.
        step: Client-only interaction mission ID.
        child: Manual server successor mission ID.
        rows: Validated numeric source fields for the route.
        placements: Mounted contact fields for the route.

    Returns:
        The scene and NPC membership required by the handoffs.

    Raises:
        ValueError: The acceptance or report contacts are incomplete or inconsistent.
    """
    error = f"Incompatible mounted area handoff for mission {step}"
    for key in (parent, step, child):
        row, placement = rows[key], placements[key]
        if any(int(row[field]) > 0 for field in ("ScriptID", "EventTriggerID")):
            raise ValueError(error)
        if row["AutoAccept"] not in ("0", "1") or row["AutoComit"] not in ("0", "1"):
            raise ValueError(error)
        for prefix, suffix, flight_field in (
            ("Acept", "", "AceptIsFly"),
            ("Comit", "", "ComitIsFly"),
            ("Tar", "0", "TarPosIsFly0"),
        ):
            flight = int(placement[flight_field])
            if flight and (flight != -1 or _contact(placement, prefix, suffix) != _MISSING_CONTACT):
                raise ValueError(error)
    if rows[child]["AutoAccept"] != "0" or rows[child]["AutoAcceptTrigerType"] not in ("0", "1"):
        raise ValueError(error)
    parent_report = _contact(placements[parent], "Comit")
    child_giver = _contact(placements[child], "Acept")
    if not (_npc_contact(parent_report) and _npc_contact(child_giver)) or parent_report[0] != child_giver[0]:
        raise ValueError(error)
    members = {parent: {parent_report[1]}, child: {child_giver[1]}, step: set()}
    step_giver = _contact(placements[step], "Acept")
    if rows[step]["AutoAccept"] == "1":
        if rows[step]["AutoAcceptTrigerType"] != "1" or step_giver != _MISSING_CONTACT:
            raise ValueError(error)
    elif rows[step]["AutoAcceptTrigerType"] not in ("0", "1") or step_giver != parent_report:
        raise ValueError(error)
    else:
        members[step].add(step_giver[1])
    step_report = _contact(placements[step], "Comit")
    if rows[step]["AutoComit"] == "1":
        if step_report != _MISSING_CONTACT:
            raise ValueError(error)
    elif step_report != child_giver:
        raise ValueError(error)
    else:
        members[step].add(step_report[1])
    return parent_report[0], members


def load_area_prerequisites(root, routes, *, catalog=None):
    """Resolve explicit client interaction bridges without admitting their missions.

    Each route must be a unique server-to-client-to-server chain, with exact
    public handoff contacts and one to three distinct area objectives. The
    mandatory mounted interaction determines each radius and duration. Actual
    terrain and execution are separate.

    Args:
        root: Mounted numeric resource root.
        routes: Server child ID to (server parent ID, client step ID).
        catalog: Optional validated mission graph indexed by mission ID.

    Returns:
        The validated area prerequisite profile indexed by server child ID.

    Raises:
        ValueError: A route, contact, objective or mounted action is incompatible.
    """
    if not routes:
        return {}
    catalog = read_mission_links(root) if catalog is None else catalog
    for child, (parent, step) in routes.items():
        if (
            any(type(key) is not int or key <= 0 or key not in catalog for key in (parent, step, child))
            or len({child, parent, step}) != 3
        ):
            raise ValueError(f"Invalid area prerequisite route for mission {child}")
    steps = {step for _, step in routes.values()}
    ids = set(routes) | steps | {parent for parent, _ in routes.values()}
    incoming = predecessor_links(catalog, set(routes) | steps)
    for child, (parent, step) in routes.items():
        if (
            catalog[parent][0]
            or catalog[child][0]
            or not catalog[step][0]
            or catalog[step][2][1] != 14
            or catalog[parent][1] != {"NextMisID0": step}
            or catalog[step][1] != {"NextMisID0": child}
            or incoming[step] != {parent: ["NextMisID0"]}
            or incoming[child] != {step: ["NextMisID0"]}
        ):
            raise ValueError(f"Ambiguous mounted area route for mission {child}")
    rows = localized_rows(root, "MisBase", ids, _MISSION_FIELDS, canonical_integers=True)
    placements = read_mission_contacts(root, ids)
    targets = localized_rows(root, "MisDictionary", steps, (*_TARGET_FIELDS, *_ACTION_FIELDS))
    counters = progress_counts(root, steps)
    logic_ids = {
        int(rows[step][f"LogicID{index}"])
        for step in steps
        for index in range(3)
        if int(rows[step][f"LogicID{index}"]) > 0
    }
    actions = _mounted_actions(root, logic_ids)
    members, result = defaultdict(set), {}
    for child, (parent, step) in routes.items():
        scene, points = _client_points(step, rows[step], targets[step], counters)
        handoff_scene, contacts = _route_contacts(parent, step, child, rows, placements)
        if scene != handoff_scene:
            raise ValueError(f"Area and handoffs require the same public scene for mission {child}")
        for key, npcs in contacts.items():
            members[key].update(npcs)
        result[child] = dict(
            area_mission_id=step, scene_class=scene, areas=_action_areas(step, rows[step], scene, points, actions)
        )
    scenes = localized_rows(
        root, "SceneClass", {entry["scene_class"] for entry in result.values()}, ("Type", "CopySceneID")
    )
    if any(row["Type"] not in ("0", "1") or int(row["CopySceneID"]) > 0 for row in scenes.values()):
        raise ValueError("An area prerequisite requires a mounted public scene")
    contacts = {key: tuple(sorted(npcs)) for key, npcs in members.items() if npcs}
    if dialogue_membership(root, contacts) != contacts.keys():
        raise ValueError("Unverified mounted area handoff dialogue")
    return result
