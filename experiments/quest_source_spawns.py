"""Bind external audited source placements to the current compiler snapshot."""

from math import dist

from acceptance_navigation import route_to
from audit_mission_targets import (
    COMMON_ACTOR,
    COMMON_SCENE,
    current_fields,
    placement_snapshot,
    point_fields,
    reference_snapshot,
    valid_point,
)

from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_rules import Defeat, SourceSpawn, contact, spawn_defeat_targets
from pwm.config.open_defeats import CONDITIONS, NPC_FIELDS, SCENE_FIELDS, target_ids
from pwm.game.global_missions import MissionArea

_BASE_FIELDS = frozenset(
    {
        "LimitID",
        "BonusID",
        "MisType",
        "LogicType",
        "LogicID0",
        "LogicID1",
        "LogicID2",
        "IsClientMis",
        "AutoAccept",
        "AutoAcceptTrigerType",
        "EventTriggerID",
    }
)


def id_row(rows, key):
    """Find a record in the numeric in-memory or round-tripped JSON index."""
    value = rows.get(str(key), rows.get(key, {})) if isinstance(rows, dict) else None
    return value if isinstance(value, dict) else {}


def checked_columns(values, required):
    """Refuse a report that omits an identity or operational comparison field."""
    if (
        not isinstance(values, (list, tuple))
        or any(not isinstance(value, str) or not value for value in values)
        or len(values) != len(set(values))
        or not set(required) <= set(values)
    ):
        raise ValueError("Source spawn review lacks current comparison columns; regenerate the ground audit")
    return tuple(values)


def reviewed_positions(review, key, details, counts, current, graph, actor_rows, scene_rows):
    """Check one current exact target and its externally reviewed static position pool.

    Args:
        review: Numeric offline target report generated from the matching local source.
        key: Mission ID explicitly selected for ordinary open defeat review.
        details: Current mounted mission references and contacts.
        counts: Explicit authored count for this objective.
        current: Current full common MisBase numeric fields.
        graph: Verified current mission branch record.
        actor_rows: Current actor rows keyed by NPC template ID.
        scene_rows: Current scene rows keyed by class ID.

    Returns:
        Distinct reviewed source placements, or an explanatory rejection.
    """
    record = id_row(review["missions"], key)
    if not record:
        return None, "no_source_review"
    slots = record.get("slots", [])
    quantity = record.get("quantity", {})
    if (
        record.get("mission_id") != key
        or record.get("type_pair") != list(graph[2])
        or record.get("reference_agreement") != "exact"
        or record.get("population") != "displayed_quota_grounded"
        or len(slots) != 1
        or slots[0].get("index") != 0
        or quantity.get("agreement") != "exact"
        or quantity.get("display_counts") != counts
        or quantity.get("authored_counts") != counts
        or not counts
        or len(counts) != 1
    ):
        return None, "source_target_or_count_unverified"
    reference = record.get("base_reference", {})
    if reference.get("comparison") != "exact" or reference.get("snapshot_sha256") != reference_snapshot(
        [current, graph[1]]
    ):
        return None, "source_base_changed"
    if record.get("controls") != {name: int(details[name]) for name in CONDITIONS}:
        return None, "source_controls_changed"
    for name, prefix in (("giver", "Acept"), ("recipient", "Comit")):
        contact = point_fields(details, prefix)
        reviewed = record.get("contacts", {}).get(name, {})
        if any(reviewed.get(field) != contact[field] for field in ("npc_id", "scene_id", "flight")) or list(
            reviewed.get("position") or ()
        ) != list(contact["position"] or ()):
            return None, "source_contact_changed"
    slot = slots[0]
    npc, scene = int(details["TarNpcDataID0"]), int(details["TarNpcSceneID0"])
    expected_table = {2: "MisKillMonster", 6: "MisLootItem"}.get(graph[2][1])
    if (
        record.get("source_table") != expected_table
        or slot.get("logic_id") != int(details["LogicID0"])
        or slot.get("typed_npc_id") != npc
        or slot.get("candidate_scene") != scene
        or slot.get("actor_comparison") != "exact"
        or slot.get("actor_kind") != "ordinary_neutral"
        or npc <= 0
        or scene <= 0
    ):
        return None, "source_target_changed"
    target = point_fields(details, "Tar", "0")
    mounted = slot.get("mounted_target", {})
    if any(mounted.get(field) != target[field] for field in ("npc_id", "scene_id", "flight")) or list(
        mounted.get("position") or ()
    ) != list(target["position"] or ()):
        return None, "source_target_position_changed"
    for key_name, lookup, distinct in (("actors", actor_rows, npc), ("scenes", scene_rows, scene)):
        evidence = id_row(review[key_name], distinct)
        if (
            evidence.get("comparison") != "exact"
            or distinct not in lookup
            or evidence.get("snapshot_sha256") != reference_snapshot(lookup[distinct])
        ):
            return None, f"source_{key_name}_changed"
    pool = id_row(id_row(review["placements"], npc), scene)
    positions = pool.get("positions", [])
    try:
        if (
            not positions
            or pool.get("source_snapshot_sha256") != placement_snapshot(npc, scene, positions)
            or len({point["placement_id"] for point in positions}) != len(positions)
        ):
            return None, "source_placements_changed"
        distinct_points = {}
        for point in sorted(positions, key=lambda value: value["placement_id"]):
            placement_id, position = point["placement_id"], point["position"]
            if type(placement_id) is not int or placement_id <= 0 or not valid_point(position):
                return None, "source_placements_invalid"
            if point.get("ground") == "on_surface":
                distinct_points.setdefault(
                    tuple(position),
                    {
                        "source_placement_id": placement_id,
                        "npc_data_id": npc,
                        "scene_class": scene,
                        "position": list(position),
                    },
                )
    except (KeyError, ValueError, TypeError, OverflowError):
        return None, "source_placements_invalid"
    if len(distinct_points) < counts[0]:
        return None, "insufficient_reviewed_source_placements"
    return list(distinct_points.values()), None


def load_source_placements(root, review, catalog, details, objectives, policy):
    """Revalidate source evidence for explicitly approved ordinary open defeat candidates.

    Args:
        root: Current mounted resource catalog.
        review: External offline target report, or None for legacy compilation.
        catalog: Current graph and numeric defeat sources.
        details: Current selected mission references and contacts.
        objectives: Pending author goal kinds and counts.
        policy: Existing explicit open defeat approvals.

    Returns:
        Source-ready pools and independent refusals for reviewed mission IDs.

    Raises:
        ValueError: A provided report is not a fingerprinted ground audit.
    """
    if review is None:
        return {}, {}
    if (
        not isinstance(review, dict)
        or review.get("mode") != "offline_review"
        or review.get("ground_check_requested") is not True
        or not all(
            isinstance(review.get(name), dict)
            for name in ("missions", "actors", "scenes", "placements", "snapshot_columns", "tables")
        )
    ):
        raise ValueError("Source spawn review must be a fingerprinted offline ground audit")
    for table in ("MisBase", "MisKillMonster", "MisLootItem", "SceneNpc", "NpcAttr", "SceneClass"):
        metadata = review["tables"].get(table)
        digest = metadata.get("sha256") if isinstance(metadata, dict) else None
        if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("Source spawn review lacks checked source table identity")
    columns = checked_columns(review.get("base_reference_columns"), _BASE_FIELDS)
    actor_columns = checked_columns(review["snapshot_columns"].get("NpcAttr"), (*COMMON_ACTOR, *NPC_FIELDS))
    scene_columns = checked_columns(review["snapshot_columns"].get("SceneClass"), (*COMMON_SCENE, *SCENE_FIELDS))
    graph = catalog[0]
    keys = {
        key
        for key, (kind, _) in objectives.items()
        if kind in ("defeat", "collect_defeat_drops")
        and str(key) in policy.mission_types
        and id_row(review["missions"], key).get("population") == "displayed_quota_grounded"
    }
    if not keys:
        return {}, {}
    base_rows = localized_rows(root, "MisBase", keys, columns, optional=True, canonical_integers=True)
    npc_ids = {npc for key in keys if (npc := int(details[key]["TarNpcDataID0"])) > 0}
    scene_ids = {scene for key in keys if (scene := int(details[key]["TarNpcSceneID0"])) > 0}
    actor_rows, _ = current_fields(root, "NpcAttr", npc_ids, actor_columns)
    scene_rows, _ = current_fields(root, "SceneClass", scene_ids, scene_columns)
    pools, reasons = {}, {}
    for key in sorted(keys):
        if key not in base_rows:
            reasons[key] = "source_base_changed"
            continue
        current = {name: int(value) for name, value in base_rows[key].items()}
        try:
            positions, reason = reviewed_positions(
                review, key, details[key], objectives[key][1], current, graph[key], actor_rows, scene_rows
            )
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            positions, reason = None, "source_review_invalid"
        if reason:
            reasons[key] = reason
        else:
            pools[key] = positions
    return pools, reasons


def compact_route(scene, start, path):
    """Preserve a route witness while joining only directly supported segments."""
    anchor = previous = tuple(start)
    result = []
    for point in path:
        point = tuple(point)
        if not scene.accepts_move(previous, point):
            raise ValueError("Invalid source defeat walking route")
        if not scene.accepts_move(anchor, point):
            result.append(list(previous))
            anchor = previous
        previous = point
    if previous != anchor:
        result.append(list(previous))
    return result


def plan_source_route(key, scene, details, actors, target_attrs, positions, count, policy, *, planner=route_to):
    """Choose actual distinct catalog locations and a checked route between contacts.

    Args:
        key: Explicit open defeat mission after numeric admission checks.
        scene: Loaded public map with its existing actors and terrain.
        details: Current mounted target and contact fields.
        actors: Current acceptance and delivery NPC attributes.
        target_attrs: Current reviewed ordinary target attributes.
        positions: Independently reviewed source placements for this exact target.
        count: Explicit author count, one replacement-free defeat per location.
        policy: Existing open defeat health and actor ID allocation.
        planner: Normal bounded route planner.

    Returns:
        Source spawn fields and a reason if no complete route was found.
    """
    city, npc = scene.class_id, int(details["TarNpcDataID0"])
    loaded = {city: scene}
    try:
        giver = contact(key, details, city, "Acept", loaded, actors, correct_height=True)
        recipient = contact(key, details, city, "Comit", loaded, actors, correct_height=True)
    except (KeyError, ValueError):
        return None, "source_contact_unavailable"
    scene = loaded[city]
    start = tuple(giver["position"])
    if not scene.accepts_entry_position(start, scene.ground_profile):
        return None, "source_giver_unreachable"
    occupied = {actor.position for actor in scene.npcs if actor.data_id == npc}
    available = [
        position
        for position in positions
        if position["npc_data_id"] == npc
        and position["scene_class"] == city
        and tuple(position["position"]) not in occupied
        and scene.ground.on_surface(position["position"])
        and scene.accepts_entry_position(tuple(position["position"]), scene.ground_profile)
    ]
    if len(available) < count:
        return None, "insufficient_current_source_placements"
    spawns = []
    for server_id in target_ids(key, count, policy):
        for position in sorted(
            available, key=lambda value: (dist(start, value["position"]), value["source_placement_id"])
        ):
            try:
                path = planner(scene, start, MissionArea(tuple(position["position"]), 0.5))
                approach = compact_route(scene, start, path)
            except (AssertionError, ValueError):
                continue
            spawns.append(SourceSpawn(server_id=server_id, approach=approach, **position))
            available.remove(position)
            start = tuple(path[-1]) if path else start
            break
        else:
            return None, "source_target_unreachable"
    try:
        path = planner(scene, start, MissionArea(tuple(recipient["position"]), recipient["radius"]))
        source_return = compact_route(scene, start, path)
    except (AssertionError, ValueError):
        return None, "source_return_unreachable"
    loot = Defeat(
        count=count,
        per_defeat=1,
        spawn=spawns,
        open_defeat_type=policy.mission_types[str(key)],
        open_defeat_hp=policy.hp,
        source_return=source_return,
    )
    try:
        spawn_defeat_targets(key, scene, details, npc, target_attrs, loot, giver=giver, recipient=recipient)
    except ValueError:
        return None, "source_route_not_verified"
    return {"defeat_spawn": [spawn.model_dump() for spawn in spawns], "source_return": source_return}, None


def source_spawn_planner(root, review, catalog, details, objectives, policy):
    """Return the optional fallback planner for current, explicitly selected evidence."""
    if review is None:
        return None
    pools, reasons = load_source_placements(root, review, catalog, details, objectives, policy)
    contacts = {
        npc for key in pools for field in ("AceptNpcDataID", "ComitNpcDataID") if (npc := int(details[key][field])) > 0
    }
    actors = (
        localized_rows(root, "NpcAttr", contacts, ("Level", "ForceId", "DialogRadius"), optional=True)
        if contacts
        else {}
    )

    def prepare(key, scene, report, policy):
        """Select a route only after the ordinary open defeat review has passed."""
        if key not in pools:
            return None, reasons.get(key)
        return plan_source_route(
            key, scene, details[key], actors, catalog[3][report["npc_data_id"]], pools[key], report["counts"][0], policy
        )

    return prepare
