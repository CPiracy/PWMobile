"""Plan bounded personal targets only for explicitly reviewed ordinary defeat jobs."""

import math
from typing import Annotated

from pydantic import AfterValidator, Field, model_validator

from pwm.config.base import Model
from pwm.config.mission_catalog import localized_rows, progress_counts, read_mission_links
from pwm.config.profile_fields import Distance, Id, IdKey
from pwm.config.quests import DistinctMissionIds
from pwm.config.starter_missions import grounded_objective
from pwm.game.global_inventory import positive_item_integer

ACTORS_PER_MISSION = 128
CONDITIONS = ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2", "AutoAccept", "AutoAcceptTrigerType", "AutoComit")
CONTACTS = (
    "AceptNpcSceneID",
    "AceptNpcDataID",
    "AceptIsFly",
    "ComitNpcSceneID",
    "ComitNpcDataID",
    "ComitIsFly",
    *(
        f"Tar{suffix}{index}"
        for index in range(3)
        for suffix in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ", "PosIsFly")
    ),
)
NPC_FIELDS = (
    "Level",
    "ForceId",
    "NpcType",
    "CombatNPC",
    "IsBoss",
    "ScriptID",
    "CombatAttrIndex",
    "ReviveTime",
    "CorpseTime",
)
SCENE_FIELDS = (
    "Type",
    "CopySceneID",
    "IsOriginalWorldLoad",
    "IsBigWorldLoad",
    "IsBattleWorldLoad",
    "BlockID",
    "SourceSceneClass",
    "IsBanDamage",
    "AreaType",
)


def require_direct_defeat_type(pair):
    """Check that the explicitly reviewed type represents the ordinary defeat logic.

    Args:
        pair: Mounted mission type and objective logic type.

    Returns:
        The validated pair.

    Raises:
        ValueError: The objective is outside the direct defeat logic.
    """
    if pair[1] != 2 and not (pair[1] == 6 and pair[0] in (1, 2, 3, 4, 5)):
        raise ValueError("An open defeat requires direct defeat or the reviewed defeat-drop logic")
    return pair


OpenDefeatType = Annotated[list[Id], Field(min_length=2, max_length=2), AfterValidator(require_direct_defeat_type)]


class OpenDefeatPolicy(Model):
    """Author approvals and a bounded deterministic grid for personal opponents."""

    hp: Id
    max_targets: Annotated[int, Field(gt=0, le=ACTORS_PER_MISSION)]
    spacing: Distance
    radius: Distance
    actor_base: Id
    mission_types: dict[IdKey, OpenDefeatType]
    self_event_missions: DistinctMissionIds = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_actor_range(self):
        """Keep generated actor IDs stable and outside the shared respawn allocation.

        Returns:
            The validated policy.

        Raises:
            ValueError: The actor range, mission selector or grid is invalid.
        """
        if not 1_000_000 <= self.actor_base < (1 << 29) - 8192 * ACTORS_PER_MISSION:
            raise ValueError("Open defeat actor range must fit below shared respawn IDs")
        if any(not 1 <= int(key) <= 8191 for key in self.mission_types):
            raise ValueError("Open defeat approval requires a valid mission ID")
        if any(self.mission_types.get(str(key)) != [2, 2] for key in self.self_event_missions):
            raise ValueError("A local self event requires an explicitly approved type-two defeat")
        if not 1 <= self.radius / self.spacing <= 64:
            raise ValueError("Open defeat spawn radius must contain a bounded grid")
        return self


def numeric(row, key):
    """Read one integer from an already validated numeric row."""
    return int(row.get(key, "-1"))


def defeat_catalog(root, keys, *, links=None):
    """Read numeric target and scene evidence once for all requested rows.

    Args:
        root: Mounted resource root.
        keys: Missions being inspected.
        links: Existing verified graph for the same catalog snapshot.

    Returns:
        The mission graph, conditions, contacts, NPC rows, scene rows and display counts.
    """
    if links is None:
        links = read_mission_links(root)
    conditions = localized_rows(root, "MisBase", keys, CONDITIONS)
    contacts = localized_rows(root, "MisDictionary", keys, CONTACTS)
    target_ids = {
        value for row in contacts.values() for index in range(3) if (value := numeric(row, f"TarNpcDataID{index}")) > 0
    }
    scene_ids = {
        value for row in contacts.values() for index in range(3) if (value := numeric(row, f"TarNpcSceneID{index}")) > 0
    }
    actors = localized_rows(root, "NpcAttr", target_ids, NPC_FIELDS, optional=True) if target_ids else {}
    scenes = localized_rows(root, "SceneClass", scene_ids, SCENE_FIELDS, optional=True) if scene_ids else {}
    return links, conditions, contacts, actors, scenes, progress_counts(root, keys)


def inspect_defeat(catalog, key, kind, counts, approved, max_targets, *, self_event=False):
    """Classify a requested defeat using exact catalog and author evidence.

    Args:
        catalog: Numeric snapshot from defeat_catalog.
        key: Mission ID.
        kind: Objective kind from the author's balance plan.
        counts: Explicit count list from the balance plan.
        approved: Expected type pair approved for this individual mission.
        max_targets: Maximum number of distinct personal actors.
        self_event: A reviewed type-two defeat may use its own event identity.

    Returns:
        Report row with the first refusal reason or the numeric candidate.
    """
    links, conditions, contacts, npcs, scenes, progress = catalog
    client, _, pair = links[key]
    base, detail = conditions[key], contacts[key]
    targets = [
        (index, numeric(detail, f"TarNpcSceneID{index}"), numeric(detail, f"TarNpcDataID{index}"))
        for index in range(3)
        if numeric(detail, f"TarNpcDataID{index}") > 0
    ]
    info = {
        "mission_id": key,
        "goal": kind,
        "type_pair": list(pair),
        "counts": counts,
        "script_id": numeric(base, "ScriptID"),
        "event_id": numeric(base, "EventTriggerID"),
        "target_slots": len(targets),
    }
    collect = kind == "collect_defeat_drops"
    if kind not in ("defeat", "collect_defeat_drops"):
        return info | {"reason": "other_combat_encounter"}
    expected_event = key if pair == (2, 6) or self_event else 0
    if (
        client
        or any(numeric(base, field) > 0 for field in ("ScriptID", "LogicID1", "LogicID2"))
        or max(0, info["event_id"]) != expected_event
    ):
        return info | {"reason": "script_or_secondary_action"}
    if (
        pair[1] != (6 if collect else 2)
        or (collect and pair[0] not in (1, 2, 3, 4, 5))
        or (self_event and pair != (2, 2))
        or (approved is not None and tuple(approved) != pair)
    ):
        return info | {"reason": "type_pair"}
    if len(targets) != 1 or targets[0][0] != 0:
        return info | {"reason": "target_slots"}
    _, city, npc_id = targets[0]
    info |= {"scene_class": city, "npc_data_id": npc_id}
    scene, npc = scenes.get(city), npcs.get(npc_id)
    if scene is None or npc is None:
        return info | {"reason": "missing_scene_npc"}
    info |= {
        "npc_level": numeric(npc, "Level"),
        "combat_attr_index": numeric(npc, "CombatAttrIndex"),
        "catalog_revive_ms": numeric(npc, "ReviveTime"),
        "catalog_corpse_ms": numeric(npc, "CorpseTime"),
    }
    if not (
        numeric(scene, "Type") in (0, 1)
        and numeric(scene, "CopySceneID") == 0
        and numeric(scene, "IsOriginalWorldLoad") == 1
        and all(
            numeric(scene, field) == 0 for field in ("IsBigWorldLoad", "IsBattleWorldLoad", "BlockID", "IsBanDamage")
        )
        and numeric(scene, "SourceSceneClass") == city
    ):
        return info | {"reason": "non_open_scene"}
    if not (
        numeric(npc, "NpcType") == 0
        and numeric(npc, "ForceId") == 2
        and numeric(npc, "CombatNPC") == 1
        and numeric(npc, "IsBoss") == 0
        and numeric(npc, "ScriptID") <= 0
        and numeric(npc, "Level") > 0
        and numeric(npc, "CombatAttrIndex") > 0
    ):
        return info | {"reason": "non_ordinary_npc"}
    if (
        numeric(base, "AutoAccept") != 0
        or numeric(base, "AutoComit") != 0
        or numeric(base, "AutoAcceptTrigerType") not in (0, 1)
    ):
        return info | {"reason": "trigger"}
    giver, recipient = (numeric(detail, field) for field in ("AceptNpcDataID", "ComitNpcDataID"))
    if not (
        numeric(detail, "AceptNpcSceneID") == city == numeric(detail, "ComitNpcSceneID")
        and giver > 0
        and recipient > 0
        and npc_id not in (giver, recipient)
    ):
        return info | {"reason": "contact_route"}
    if any(numeric(detail, field) != 0 for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")):
        return info | {"reason": "flight"}
    if counts is None or len(counts) != 1 or not positive_item_integer(counts[0]):
        return info | {"reason": "missing_exact_count"}
    if counts[0] > max_targets:
        return info | {"reason": "target_limit"}
    if progress.get(key) != counts:
        return info | {"reason": "count_mismatch"}
    if approved is None:
        return info | {"reason": "unapproved_open_defeat"}
    return info | {"reason": "numeric_ready"}


def verified_open_defeat(catalog, key, count, pair, scene, *, event_id=None):
    """Revalidate a published explicit rule against current mounted data.

    Args:
        catalog: Batch of verified numeric fields and localized counts.
        key: Exact mission selector, never a shared limit.
        count: Authored number of unique defeats.
        pair: Approved mounted type pair for this mission.
        scene: Loaded destination scene.
        event_id: Explicit local approval of the mounted self event, if present.

    Raises:
        ValueError: The mission is no longer an ordinary supported personal defeat.
    """
    kind = "collect_defeat_drops" if pair[1] == 6 else "defeat"
    evidence = inspect_defeat(
        catalog, key, kind, [count], pair, ACTORS_PER_MISSION, self_event=tuple(pair) == (2, 2) and event_id == key
    )
    if (
        evidence["reason"] != "numeric_ready"
        or (evidence["event_id"] if evidence["event_id"] > 0 else None) != event_id
        or scene.class_id != evidence["scene_class"]
        or not scene.supports_public_return
        or not scene.require_ground_contact
    ):
        raise ValueError(f"Open defeat {key}: {evidence['reason']}")


def target_ids(key, count, policy):
    """Assign fixed actor identities independent of candidate ordering and other goals.

    Args:
        key: Mission ID.
        count: Number of needed distinct actors.
        policy: The bounded spawn allocation.

    Returns:
        Actor IDs in stable order.
    """
    return range(policy.actor_base + key * ACTORS_PER_MISSION, policy.actor_base + key * ACTORS_PER_MISSION + count)


def candidate_spawns(key, scene, contact, npc, count, policy):
    """Find enough distinct grounded points using the ordinary mission spawn validator.

    Args:
        key: Mission ID.
        scene: Loaded public map with its existing actors.
        contact: Mounted mission target coordinates.
        npc: Validated ordinary NPC attributes.
        count: Number of personal opponents.
        policy: The authored spawn spacing and limit.

    Returns:
        Verified author spawn documents, or None when the grid cannot fit the objective.
    """
    from pwm.config.mission_rules import Defeat, Spawn, spawn_defeat_targets

    point = tuple(float(contact[f"TarPos{axis}0"]) for axis in "XYZ")
    grounded_objective(key, scene.class_id, point, scene.ground)
    steps = int(policy.radius / policy.spacing)
    offsets = sorted(
        (
            (x, z)
            for x in range(-steps, steps + 1)
            for z in range(-steps, steps + 1)
            if math.hypot(x, z) * policy.spacing <= policy.radius
        ),
        key=lambda offset: (offset[0] ** 2 + offset[1] ** 2, offset),
    )
    ids = target_ids(key, count, policy)
    spawns = []
    for x, z in offsets:
        spawn = Spawn(server_id=ids[len(spawns)], offset=[x * policy.spacing, z * policy.spacing])
        try:
            scene = spawn_defeat_targets(
                key,
                scene,
                contact,
                numeric(contact, "TarNpcDataID0"),
                npc,
                Defeat(count=1, per_defeat=1, spawn=[spawn]),
            )
        except ValueError:
            continue
        spawns.append(spawn.model_dump())
        if len(spawns) == count:
            return spawns
    return None


def plan_open_defeats(catalog, scenes, objectives, policy, *, source_planner=None):
    """Report each pending defeat and prepare only explicitly approved ordinary candidates.

    Args:
        catalog: Verified numeric fields for all candidates in this pass.
        scenes: Current loaded scene profiles by class ID.
        objectives: Map of mission IDs to author objective kind and explicit count list.
        policy: Explicit mission approvals and local spawn settings.
        source_planner: Optional independently reviewed source-position fallback.

    Returns:
        Report rows by mission ID, with offer fields only on geometry-checked candidates.
    """
    if not objectives:
        return {}
    reports = {}
    for key, (kind, counts) in sorted(objectives.items()):
        approval = policy.mission_types.get(str(key))
        report = inspect_defeat(
            catalog, key, kind, counts, approval, policy.max_targets, self_event=key in policy.self_event_missions
        )
        reports[key] = report
        if report["reason"] != "numeric_ready":
            continue
        scene = scenes.get(report["scene_class"])
        if scene is None or not scene.supports_public_return or not scene.require_ground_contact:
            report["reason"] = "missing_scene"
            continue
        ids = target_ids(key, counts[0], policy)
        if any(actor.server_id in ids for actor in scene.npcs):
            report["reason"] = "actor_id_collision"
            continue
        try:
            spawns = candidate_spawns(key, scene, catalog[2][key], catalog[3][report["npc_data_id"]], counts[0], policy)
        except (ValueError, OverflowError):
            spawns = None
        if spawns:
            placement_offer = {"defeat_spawn": spawns}
        elif source_planner is not None:
            placement_offer, reason = source_planner(key, scene, report, policy)
            if reason:
                report["source_placement_reason"] = reason
            if placement_offer:
                report["placement_source"] = "audited_scene_npc"
        else:
            placement_offer = None
        if not placement_offer:
            report["reason"] = "unreachable_target_surface"
            continue
        offer = placement_offer | {"open_defeat_type": list(approval), "open_defeat_hp": policy.hp}
        if report["event_id"] > 0:
            offer["event_id"] = report["event_id"]
        report.update(reason="ready", offer=offer)
    return reports
