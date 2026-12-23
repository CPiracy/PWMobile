"""Resolve mounted evidence for a timed private carry and subsequent public report."""

import math
from collections import defaultdict

from pwm.config.mission_areas import _mounted_actions
from pwm.config.mission_catalog import (
    localized_rows,
    predecessor_links,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
)
from pwm.config.mission_dialogues import dialogue_membership

_MISSION_FIELDS = (
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
    "LogicID0",
    "LogicID1",
    "LogicID2",
    "ScriptID",
    "EventTriggerID",
    "RealMisId",
    "AddSpeedBuff",
    "IsCanAbandon",
    "IsCanAskHelp",
    "IsFriendMis",
    *(f"MisStateNeedMove{index}" for index in range(1, 5)),
)
_MISSING_CONTACT = (-1, -1, -1.0, -1.0, -1.0)
_SECONDARY_TARGETS = tuple(
    f"Tar{field}{index}" for index in (1, 2) for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
)
_EXTRA_CONTACT_FIELDS = (
    *_SECONDARY_TARGETS,
    "TarPosIsFly1",
    "TarPosIsFly2",
    "UsableItemID",
    "UnhideNpcDataID",
    "IsAutoPickUp",
    "PrepareAutoPickupTime",
)
_CARRY_ACTION_FIELDS = {
    "ItemDataID": -1,
    "ItemCount": 0,
    "IsDelAbandon": 0,
    "TarIndex": -1,
    "FlyState": 0,
    "ActionIdPlayer": -1,
    "ActionIdNpc": -1,
    "EffectIdPlayer": -1,
    "EffectIdNpc": -1,
    "SoundIndex": -1,
    "PaoNpcLastTime": 0,
    "CameraRockId": -1,
    "WorldDarkId": -1,
    "ActionId": 20,
    "EffectId": -1,
    "EffectYPos": 0,
    "SoundId": -1,
}
_CLIENT_NPC_FIELDS = (
    "SceneID",
    "DataID",
    "FlyDataID",
    "PosX",
    "PosY",
    "PosZ",
    "FlyStat",
    "CreateMisId",
    "CreateMisState",
    "RemoveMisId",
    "RemoveMisState",
    "QiYuTargetID",
    "CreatType",
    "NoCutOut",
    "FellowDistance",
    "FellowDir",
    "ForbidSceneType0",
    "ForbidSceneType1",
    "ForbidSceneType2",
    "MinCreateDate",
    "MaxCreateDate",
)
_PASSIVE_NPC_FIELDS = {
    "FlyStat": 0,
    "QiYuTargetID": -1,
    "CreatType": 0,
    "NoCutOut": 0,
    "FellowDistance": -1,
    "FellowDir": -1,
    "ForbidSceneType0": -1,
    "ForbidSceneType1": -1,
    "ForbidSceneType2": -1,
    "MinCreateDate": -1,
    "MaxCreateDate": -1,
}
_SCENE_FIELDS = (
    "Type",
    "CopySceneID",
    "Near_SceneID",
    "SourceSceneClass",
    "Near_x",
    "Near_y",
    "Near_z",
    "SupportReconnect",
)


def escort_routes(catalog, reports):
    """Derive each selected survey and client action without trusting shortcuts.

    Args:
        catalog: Mounted mission graph.
        reports: Approved endpoint IDs.

    Returns:
        Survey and action IDs by verified endpoint.

    Raises:
        ValueError: A report lacks one unambiguous timed action and survey.
    """
    if not reports:
        return {}
    incoming = predecessor_links(catalog, reports)
    actions = {}
    for key in reports:
        steps = [k for k in incoming[key] if catalog[k][0]]
        if len(steps) != 1:
            raise ValueError(f"Missing unique escort action for mission {key}")
        actions[key] = steps[0]
    parents = predecessor_links(catalog, set(actions.values()))
    routes = {}
    for key, step in actions.items():
        if len(parents[step]) != 1:
            raise ValueError(f"Missing unique escort survey for mission {key}")
        routes[key] = (next(iter(parents[step])), step)
    _route_chains(catalog, routes)
    return routes


def _route_chains(catalog, routes):
    """Find the preceding private walk and require the complete four-stage branch shape.

    Args:
        catalog: Validated mission graph, including client-only flags and type pairs.
        routes: Server child IDs mapped to the selected survey parent and client carry.

    Returns:
        Private walk, survey parent, carry and public report mission IDs by child.
    Raises:
        ValueError: A selected route has an extra, conditional or mismatched entry.
    """
    for child, pair in routes.items():
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or any(type(key) is not int or key <= 0 or key not in catalog for key in (child, *pair))
            or len({child, *pair}) != 3
        ):
            raise ValueError(f"Invalid escort route for mission {child}")
    keys = set(routes) | {key for pair in routes.values() for key in pair}
    incoming = predecessor_links(catalog, keys)
    result = {}
    for child, (parent, step) in sorted(routes.items()):
        parents = incoming[parent]
        if len(parents) != 1 or next(iter(parents.values())) != ["NextMisID0"]:
            raise ValueError(f"Ambiguous escort route for mission {child}: survey predecessor")
        previous = next(iter(parents))
        chain = (previous, parent, step, child)
        if (
            len(set(chain)) != 4
            or tuple((catalog[key][0], catalog[key][2]) for key in chain)
            != ((False, (2, 5)), (False, (2, 5)), (True, (2, 14)), (False, (2, 5)))
            or catalog[previous][1] != {"NextMisID0": parent, "NextMisID1": child}
            or catalog[parent][1] != {"NextMisID0": step, "NextMisID1": child}
            or catalog[step][1] != {"NextMisID0": child}
            or incoming[step] != {parent: ["NextMisID0"]}
            or incoming[child] != {previous: ["NextMisID1"], parent: ["NextMisID1"], step: ["NextMisID0"]}
        ):
            raise ValueError(f"Ambiguous escort route for mission {child}: carry and direct entries")
        result[child] = chain
    return result


def _check_shapes(chain, rows, counts):
    """Match one ordered survey family with an explicit timed action and scripted report.

    Args:
        chain: Ordered private walk, survey, carry and delivery IDs.
        rows: Validated mission source fields.
        counts: Displayed objective totals by mission ID.

    Raises:
        ValueError: A stage has a conflicting action, script, objective count or family ID.
    """
    child = chain[-1]
    real_ids = [int(rows[key]["RealMisId"]) for key in chain]
    if real_ids[0] <= 0 or real_ids != list(range(real_ids[0], real_ids[0] + len(chain))):
        raise ValueError(f"Incompatible escort mission shape for mission {child}: family order")
    for index, key in enumerate(chain):
        row = rows[key]
        if counts.get(key) != [1]:
            raise ValueError(f"Invalid escort objective count for mission {key}")
        if (
            int(row["LogicID0"]) <= 0
            or any(int(row[f"LogicID{i}"]) > 0 for i in (1, 2))
            or int(row["AutoAccept"]) != int(index in (1, 3))
            or int(row["AutoAcceptTrigerType"]) != 1
            or int(row["AutoComit"]) != int(index < 3)
            or int(row["AddSpeedBuff"]) != int(index in (0, 3))
            or int(row["IsCanAbandon"]) not in (0, 1)
            or any(int(row[field]) != 0 for field in ("IsCanAskHelp", "IsFriendMis"))
            or any(int(row[f"MisStateNeedMove{i}"]) > 0 for i in range(1, 5))
            or any((int(row[field]) > 0) != (index == 3) for field in ("ScriptID", "EventTriggerID"))
        ):
            raise ValueError(f"Incompatible escort mission shape for mission {key}")


def _contact(row, prefix, suffix=""):
    """Read an independently mounted scene, NPC and three-coordinate contact.

    Args:
        row: Mounted mission placement fields.
        prefix: Contact kind as written by the catalog.
        suffix: Target slot or empty for a dialogue contact.

    Returns:
        Scene ID, NPC ID and XYZ components in catalog order.
    """
    return (
        int(row[f"{prefix}NpcSceneID{suffix}"]),
        int(row[f"{prefix}NpcDataID{suffix}"]),
        *(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ"),
    )


def _valid_point(point):
    """Recognize a finite, explicit source coordinate."""
    return all(math.isfinite(value) and value != -1 and abs(value) <= 1e7 for value in point)


def _route_contacts(chain, placements, extra):
    """Require four ordered private objectives followed by one public NPC report.

    Args:
        chain: Ordered mission IDs for the escort route.
        placements: First-target, giver and delivery fields.
        extra: Secondary target and item interaction fields.

    Returns:
        Private scene ID, ordered private XYZ positions, dictionary carry NPC and public delivery.
    Raises:
        ValueError: Contacts imply a different scene, flight, extra action or unknown delivery.
    """
    _, _, step, child = chain
    targets = [_contact(placements[key], "Tar", "0") for key in chain]
    scene = targets[0][0]
    positions = [target[2:] for target in targets]
    for key, target in zip(chain, targets, strict=True):
        row = placements[key]
        fields = extra[key]
        if (
            scene <= 0
            or target[0] != scene
            or not _valid_point(target[2:])
            or (key != step and target[1] != -1)
            or target[1] < -1
            or target[1] == 0
            or _contact(row, "Acept") != _MISSING_CONTACT
            or (key != child and _contact(row, "Comit") != _MISSING_CONTACT)
            or any(int(row[field]) != 0 for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            or any(_contact(fields, "Tar", str(index)) != _MISSING_CONTACT for index in (1, 2))
            or any(
                int(fields[field]) != 0
                for field in ("TarPosIsFly1", "TarPosIsFly2", "IsAutoPickUp", "PrepareAutoPickupTime")
            )
            or any(int(fields[field]) > 0 for field in ("UsableItemID", "UnhideNpcDataID"))
        ):
            raise ValueError(f"Incompatible escort private contacts for mission {key}")
    if len(set(positions)) != len(positions):
        raise ValueError(f"Ambiguous escort private contacts for mission {child}")
    delivery_scene, npc_id, *point = _contact(placements[child], "Comit")
    if delivery_scene <= 0 or delivery_scene == scene or npc_id <= 0 or not _valid_point(point):
        raise ValueError(f"Missing public escort delivery for mission {child}")
    delivery = dict(scene_class=delivery_scene, npc_data_id=npc_id, position=point)
    dictionary_npc = targets[2][1]
    return scene, positions, dictionary_npc if dictionary_npc > 0 else None, delivery


def _carry_action(step, logic_id, scene, point, endpoint, actions):
    """Require the actual timed stationary carry action at its exact dictionary position.

    Args:
        step: Client carry mission ID.
        logic_id: Mounted action reference.
        scene: Verified private scene class.
        point: Exact private carry location.
        endpoint: Following private reporting location.
        actions: Validated mounted actions by logic ID.

    Returns:
        The mounted action identity, contact, radius and duration.
    Raises:
        ValueError: The action, location, duration or item/effect fields are incompatible.
    """
    row = actions[logic_id]
    error = f"Incompatible mounted carry action {logic_id} for mission {step}"
    try:
        position = tuple(float(row[f"TarPos{axis}"]) for axis in "XYZ")
        radius = float(row["TarPosRadius"])
        seconds = int(row["ActionTime"])
        supported = all(float(row[field]) == value for field, value in _CARRY_ACTION_FIELDS.items())
    except (ValueError, OverflowError):
        raise ValueError(error) from None
    if (
        int(row["TarSceneID"]) != scene
        or position != point
        or not supported
        or not math.isfinite(radius)
        or not 0 < radius < math.dist(point, endpoint)
        or not 0 < seconds < 2**31
    ):
        raise ValueError(error)
    return dict(
        logic_id=logic_id, action_id=int(row["ActionId"]), position=list(position), radius=radius, seconds=seconds
    )


def _npc_evidence(rows, created, removed, state, *, label, required):
    """Identify a single passive client actor with exact mission-state lifetime.

    An absent rescue actor is allowed only if the dictionary does not promise
    an NPC. An ambiguous actor or a different lifecycle never establishes proof.

    Args:
        rows: Mounted NPC rows at the already verified coordinates.
        created: Mission whose state creates this actor.
        removed: Mission whose state removes this actor.
        state: Required removal state in the mounted client table.
        label: Contact kind used in rejection diagnostics.
        required: Whether the actor must exist at the coordinates.

    Returns:
        Exact client NPC and data IDs and their lifecycle fields, or None.
    Raises:
        ValueError: A required actor is missing or its source evidence conflicts.
    """
    error = f"Unverified escort {label} for mission {removed}"
    if not rows and not required:
        return None
    if len(rows) != 1:
        raise ValueError(error)
    ((npc_id, row),) = rows
    data_id = int(row["DataID"])
    if (
        data_id <= 0
        or int(row["FlyDataID"]) != data_id
        or int(row["CreateMisId"]) != created
        or int(row["CreateMisState"]) != 2
        or int(row["RemoveMisId"]) != removed
        or int(row["RemoveMisState"]) != state
        or any(float(row[field]) != value for field, value in _PASSIVE_NPC_FIELDS.items())
    ):
        raise ValueError(error)
    return dict(
        client_npc_id=npc_id,
        npc_data_id=data_id,
        create_mission_id=created,
        create_state=2,
        remove_mission_id=removed,
        remove_state=state,
    )


def _return_scene(child, scene, delivery, scenes):
    """Check the private copy and its declared public source without choosing an exit landing.

    Args:
        child: Server delivery mission ID.
        scene: Private objective scene ID.
        delivery: Mounted public reporting contact.
        scenes: Mounted scene records indexed by class ID.

    Returns:
        Linked copy ID and its numeric public source entry reference.
    Raises:
        ValueError: Private admission or public return evidence is inconsistent.
    """
    private = scenes[scene]
    public_id = delivery["scene_class"]
    public = scenes[public_id]
    copy_id = int(private["CopySceneID"])
    point = [float(private[f"Near_{axis}"]) for axis in "xyz"]
    if (
        int(private["Type"]) != 2
        or copy_id <= 0
        or int(private["SupportReconnect"]) != 1
        or int(private["Near_SceneID"]) != public_id
        or int(private["SourceSceneClass"]) != public_id
        or int(public["Type"]) not in (0, 1)
        or int(public["CopySceneID"]) > 0
        or not _valid_point(point)
    ):
        raise ValueError(f"Unverified escort return scene for mission {child}")
    return copy_id, point


def load_escort_prerequisites(root, routes, *, catalog=None):
    """Load confirmed private carry routes from the mounted numeric catalog.

    The established server survey precedes one timed client action. Its client
    state creates the next private endpoint, whose copy script is linked to a
    public report. Direct source links remain evidence only. Source entry
    coordinates identify the public scene relationship, not an actual exit
    landing or a terrain-checked walking path.

    Args:
        root: Mounted numeric resource root.
        routes: Server child ID to (verified server survey parent ID, client carry ID).
        catalog: Already mounted graph from this load, if available.

    Returns:
        Ordered carry, endpoint, copy and public delivery evidence by server child ID.
    Raises:
        ValueError: A route, action, actor, copy or dialogue cannot be uniquely verified.
    """
    if not routes:
        return {}
    chains = _route_chains(catalog if catalog is not None else read_mission_links(root), routes)
    ids = {key for chain in chains.values() for key in chain}
    rows = localized_rows(root, "MisBase", ids, _MISSION_FIELDS, canonical_integers=True)
    placements = read_mission_contacts(root, ids)
    extra = localized_rows(root, "MisDictionary", ids, _EXTRA_CONTACT_FIELDS)
    counts = progress_counts(root, ids)
    contacts = {}
    for child, chain in chains.items():
        _check_shapes(chain, rows, counts)
        contacts[child] = _route_contacts(chain, placements, extra)
    actions = _mounted_actions(root, {int(rows[chain[2]]["LogicID0"]) for chain in chains.values()})
    private_ids = {contact[0] for contact in contacts.values()}
    scene_ids = private_ids | {contact[3]["scene_class"] for contact in contacts.values()}
    scenes = localized_rows(root, "SceneClass", scene_ids, _SCENE_FIELDS)
    returns = {
        child: _return_scene(child, scene, delivery, scenes) for child, (scene, _, _, delivery) in contacts.items()
    }
    copies = localized_rows(
        root, "CopyScene", {copy for copy, _ in returns.values()}, ("IsOpen", "ScriptID", "EnterMode")
    )
    npcs = defaultdict(list)
    for npc_id, row in localized_rows(root, "ClientNpc", None, _CLIENT_NPC_FIELDS).items():
        scene = int(row["SceneID"])
        if scene in private_ids:
            npcs[scene, tuple(float(row[f"Pos{axis}"]) for axis in "XYZ")].append((npc_id, row))

    result, private_npc_ids = {}, set()
    for child, (previous, parent, step, _) in chains.items():
        scene, positions, dictionary_npc, delivery = contacts[child]
        previous_point, parent_point, action_point, endpoint = positions
        copy_id, source_entry = returns[child]
        copy, script_id, event_id = copies[copy_id], int(rows[child]["ScriptID"]), int(rows[child]["EventTriggerID"])
        if int(copy["IsOpen"]) != 1 or int(copy["EnterMode"]) != 1 or int(copy["ScriptID"]) != script_id:
            raise ValueError(f"Unverified escort copy script for mission {child}")
        action = _carry_action(step, int(rows[step]["LogicID0"]), scene, action_point, endpoint, actions)
        end = _npc_evidence(npcs[scene, endpoint], step, child, 2, label="endpoint", required=True)
        actor = _npc_evidence(
            npcs[scene, action_point], previous, child, 4, label="rescue actor", required=dictionary_npc is not None
        )
        if dictionary_npc is not None and dictionary_npc not in (actor["npc_data_id"], end["npc_data_id"]):
            raise ValueError(f"Conflicting escort rescue actor for mission {step}")
        private_npc_ids.add(end["npc_data_id"])
        if actor is not None:
            private_npc_ids.add(actor["npc_data_id"])
        action.update(actor=actor, dictionary_npc_id=dictionary_npc)
        result[child] = dict(
            previous_id=previous,
            parent_id=parent,
            client_mission_id=step,
            previous_position=list(previous_point),
            parent_position=list(parent_point),
            scene_class=scene,
            copy_scene_id=copy_id,
            script_id=script_id,
            event_id=event_id,
            direct_entry_ids=[previous, parent],
            action=action,
            endpoint=dict(logic_id=int(rows[child]["LogicID0"]), position=list(endpoint), **end),
            delivery=delivery,
            public_scene_class=delivery["scene_class"],
            source_entry=source_entry,
        )
    if any(
        int(row["NpcType"]) != 0 or int(row["DialogID"]) > 0
        for row in localized_rows(root, "NpcAttr", private_npc_ids, ("NpcType", "DialogID")).values()
    ):
        raise ValueError("An escort client actor is not a passive mounted marker")
    members = {child: (entry["delivery"]["npc_data_id"],) for child, entry in result.items()}
    if missing := members.keys() - dialogue_membership(root, members):
        raise ValueError(f"Unverified escort delivery dialogue for missions {sorted(missing)}")
    return result
