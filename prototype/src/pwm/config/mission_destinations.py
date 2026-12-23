"""Locate numerically supported quest travel destinations in mounted tables."""

from collections import defaultdict
from math import isfinite
from pathlib import Path

from pwm.config.mission_catalog import localized_rows, predecessor_links, read_mission_contacts, read_mission_links
from pwm.config.mission_dialogues import dialogue_membership
from pwm.game.navigation import PoleGrid


def locate_mission_destinations(root, ids, *, catalog=None):
    """Resolve direct map destinations and checked portal redirects in one pass.

    The target scene can describe a public portal, rather than its private
    destination. Match the precise mounted entrance and require a unique
    corroborating contact in the immediate server successor. A shared entrance
    alone does not distinguish different private copies.
    An objective-only successor can corroborate an entrance when there is one
    unconditional server edge and no competing contact or predecessor.

    Args:
        root: Mounted resource catalog root.
        ids: Mission IDs whose travel objective has already been identified.
        catalog: Optional validated mission links indexed by mission ID.

    Returns:
        Numeric destination evidence and a resolution reason per requested ID.

    Raises:
        ValueError: A requested mission or mounted numeric reference is invalid.
    """
    ids = set(ids)
    if not ids:
        return {}
    catalog = read_mission_links(root) if catalog is None else catalog
    if any(key not in catalog or catalog[key][0] for key in ids):
        raise ValueError("Destination review requires known server mission IDs")
    successors = {
        key: {child for child in catalog[key][1].values() if child in catalog and not catalog[child][0]} for key in ids
    }
    incoming = predecessor_links(catalog, set().union(*successors.values()))
    contacts = localized_rows(
        root,
        "MisDictionary",
        ids.union(*successors.values()),
        ("AceptNpcSceneID", "ComitNpcSceneID", "TarNpcSceneID0", "TarPosX0", "TarPosY0", "TarPosZ0"),
    )
    scenes = localized_rows(
        root, "SceneClass", None, ("Type", "CopySceneID", "Near_SceneID", "Near_x", "Near_y", "Near_z")
    )
    entrances = defaultdict(set)
    for key, scene in scenes.items():
        near = int(scene["Near_SceneID"])
        point = tuple(float(scene[f"Near_{axis}"]) for axis in "xyz")
        if (
            scene["Type"] == "2"
            and int(scene["CopySceneID"]) > 0
            and near > 0
            and all(isfinite(value) and value != -1 for value in point)
        ):
            entrances[near, point].add(key)
    result = {}
    for key in sorted(ids):
        row = contacts[key]
        target = int(row["TarNpcSceneID0"])
        giver_scene = int(row["AceptNpcSceneID"])
        point = tuple(float(row[f"TarPos{axis}0"]) for axis in "XYZ")
        successor_scenes = {
            int(contacts[child][field])
            for child in successors[key]
            for field in ("AceptNpcSceneID", "ComitNpcSceneID")
            if int(contacts[child][field]) > 0
        }
        successor_target_scenes = {
            int(contacts[child]["TarNpcSceneID0"])
            for child in successors[key]
            if int(contacts[child]["TarNpcSceneID0"]) > 0
            and all(
                isfinite(float(contacts[child][f"TarPos{axis}0"])) and float(contacts[child][f"TarPos{axis}0"]) != -1
                for axis in "XYZ"
            )
        }
        candidates = entrances.get((target, point), set())
        source, destination, portal_scene, portal_position = None, None, None, None
        portal_confirmation = None
        if target <= 0:
            reason = "missing_target"
        elif target not in scenes:
            reason = "unknown_target"
        elif scenes[target]["Type"] == "2" and int(scenes[target]["CopySceneID"]) > 0:
            source, destination, reason = "direct", target, "direct_private"
        elif candidates:
            source, portal_scene, portal_position = "portal", target, list(point)
            corroborated = candidates & successor_scenes
            target_corroborated = candidates & successor_target_scenes
            child = next(iter(successors[key]), None)
            unique_edge = (
                child is not None
                and catalog[key][1] == {"NextMisID0": child}
                and incoming[child] == {key: ["NextMisID0"]}
            )
            if target_corroborated and successor_scenes and target_corroborated != corroborated:
                reason = "conflicting_successor_scenes"
            elif len(corroborated) == 1:
                destination, reason = next(iter(corroborated)), "portal_confirmed"
                portal_confirmation = "successor_contact"
            elif not successor_scenes and unique_edge and len(target_corroborated) == 1:
                destination, reason = next(iter(target_corroborated)), "portal_confirmed"
                portal_confirmation = "successor_target"
            elif len(candidates) > 1:
                reason = "ambiguous_portal"
            else:
                reason = "portal_unconfirmed"
        elif (
            scenes[target]["Type"] in ("0", "1")
            and target == int(row["ComitNpcSceneID"])
            and giver_scene in scenes
            and scenes[giver_scene]["Type"] in ("0", "1")
            and giver_scene != target
        ):
            source, destination, reason = "direct", target, "direct_public"
        else:
            reason = "unverified_destination"
        result[key] = {
            "source": source,
            "target_scene": target,
            "portal_scene": portal_scene,
            "portal_position": portal_position,
            "destination_scene": destination,
            "portal_candidates": sorted(candidates),
            "successor_scenes": sorted(successor_scenes),
            "successor_target_scenes": sorted(successor_target_scenes),
            "portal_confirmation": portal_confirmation,
            "reason": reason,
        }
    return result


def mounted_ground(root, row, scene_id):
    """Load the mounted navigation grid for one catalog scene.

    Args:
        root: Mounted numeric tables and terrain directory.
        row: SceneClass record containing its POLE reference.
        scene_id: Scene class for diagnostics.

    Returns:
        Absolute terrain path and its parsed grid.

    Raises:
        ValueError: The catalog path does not identify a mounted POLE file.
    """
    directory = (root / "SubResPackage/Map").resolve(strict=True)
    poles = (directory / Path(row["ScenePolesInfo"]).name).resolve(strict=True)
    if not poles.is_relative_to(directory) or poles.suffix.casefold() != ".poles" or not poles.is_file():
        raise ValueError(f"Invalid mounted terrain for scene {scene_id}")
    return poles, PoleGrid(poles.read_bytes())


def validate_portal_arrival(root, mission_id, source, destination, *, catalog=None):
    """Verify a manual portal mission without admitting it or its successor.

    Require a stationary NPC portal, a single mounted server successor, a
    corroborated private destination and supported entrance terrain.

    Args:
        root: Mounted numeric resource directory.
        mission_id: Explicitly selected portal mission.
        source: Public portal scene.
        destination: Private arrival scene.
        catalog: Optional validated mission links.

    Raises:
        ValueError: The entry, successor or mounted contact is incompatible.
    """
    catalog = read_mission_links(root) if catalog is None else catalog
    error = f"Incompatible mounted portal entry for mission {mission_id}"
    if mission_id not in catalog:
        raise ValueError(error)
    client, links, pair = catalog[mission_id]
    if client or pair != (3, 7) or links.keys() != {"NextMisID0"}:
        raise ValueError(error)
    successor = links["NextMisID0"]
    if (
        successor not in catalog
        or catalog[successor][0]
        or predecessor_links(catalog, {successor})[successor] != {mission_id: ["NextMisID0"]}
    ):
        raise ValueError(error)
    flags = ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID", "AutoAccept", "AutoAcceptTrigerType", "AutoComit")
    rows = localized_rows(root, "MisBase", {mission_id, successor}, flags, canonical_integers=True)
    row = rows[mission_id]
    placement = read_mission_contacts(root, {mission_id})[mission_id]
    special_fields = (
        "UnhideNpcDataID",
        "UsableItemID",
        "IsAutoSearch",
        "AutoBattleAfterSearch",
        "IsAutoPickUp",
        "PrepareAutoPickupTime",
        "SkipAcceptUI",
        "InUnAceptList",
    )
    special = localized_rows(root, "MisDictionary", {mission_id}, special_fields, canonical_integers=True)[mission_id]
    actor = int(placement["AceptNpcDataID"])
    point = tuple(float(placement[f"AceptPos{axis}"]) for axis in "XYZ")
    if (
        row["AutoAccept"] != "0"
        or row["AutoAcceptTrigerType"] not in ("0", "1")
        or row["AutoComit"] != "1"
        or rows[successor]["AutoAccept"] != "1"
        or rows[successor]["AutoAcceptTrigerType"] != "1"
        or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID"))
        or special["InUnAceptList"] != "1"
        or any(int(special[field]) > 0 for field in ("UnhideNpcDataID", "UsableItemID"))
        or any(special[field] != "0" for field in special_fields[2:-1])
        or actor <= 0
        or int(placement["AceptNpcSceneID"]) != source
        or int(placement["AceptIsFly"])
        or int(placement["TarPosIsFly0"])
        or int(placement["ComitIsFly"]) not in (-1, 0)
        or any(float(placement[f"Comit{field}"]) != -1 for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ"))
        or any(
            float(placement[f"Tar{field}0"]) != float(placement[f"Acept{field}"])
            for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
        )
        or mission_id not in dialogue_membership(root, {mission_id: (actor,)})
    ):
        raise ValueError(error)
    evidence = locate_mission_destinations(root, {mission_id}, catalog=catalog)[mission_id]
    if (
        evidence["reason"] != "portal_confirmed"
        or evidence["portal_confirmation"] != "successor_target"
        or evidence["portal_scene"] != source
        or evidence["destination_scene"] != destination
        or evidence["portal_position"] != list(point)
    ):
        raise ValueError(error)
    source_row = localized_rows(root, "SceneClass", {source}, ("Type", "CopySceneID", "ScenePolesInfo"))[source]
    if source_row["Type"] not in ("0", "1") or int(source_row["CopySceneID"]) > 0:
        raise ValueError(error)
    _, ground = mounted_ground(root, source_row, source)
    if not ground.on_surface(point):
        raise ValueError(f"Unsupported mounted portal contact for mission {mission_id}")
    ground.resolve_entry(point)
