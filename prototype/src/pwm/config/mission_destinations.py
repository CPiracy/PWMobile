"""Locate numerically supported quest travel destinations in mounted tables."""

from collections import defaultdict
from math import isfinite

from pwm.config.mission_catalog import localized_rows, read_mission_links


def locate_mission_destinations(root, ids, *, catalog=None):
    """Resolve direct map destinations and checked portal redirects in one pass.

    The target scene can describe a public portal, rather than its private
    destination. Match the precise mounted entrance and require a unique
    corroborating contact in the immediate server successor. A shared entrance
    alone does not distinguish different private copies.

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
        candidates = entrances.get((target, point), set())
        source, destination, portal_scene, portal_position = None, None, None, None
        if target <= 0:
            reason = "missing_target"
        elif target not in scenes:
            reason = "unknown_target"
        elif scenes[target]["Type"] == "2" and int(scenes[target]["CopySceneID"]) > 0:
            source, destination, reason = "direct", target, "direct_private"
        elif candidates:
            source, portal_scene, portal_position = "portal", target, list(point)
            corroborated = candidates & successor_scenes
            if len(corroborated) == 1:
                destination, reason = next(iter(corroborated)), "portal_confirmed"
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
            "reason": reason,
        }
    return result
