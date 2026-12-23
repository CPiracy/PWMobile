"""Read the starter objective and its guide from localized world resources."""

from dataclasses import replace
from graphlib import TopologicalSorter

from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import (
    localized_rows,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
    unconditional_predecessors,
)
from pwm.game.global_game import SceneNpc
from pwm.game.global_inventory import positive_item_integer


def mission_documents(paths, *, section=None):
    """Read each mission input and unwrap its explicit TOML section.

    Args:
        paths: A single input path or a list of input paths.
        section: Exact TOML root key required by the consumer, or None for JSON-only inputs.

    Yields:
        The input path and the decoded document for each source.

    Raises:
        ValueError: No files were selected or a document is ambiguous.
    """
    if not paths:
        raise ValueError("Expected a mission document")
    for path in paths if isinstance(paths, list) else [paths]:
        document = read_profile_document(path)
        if path.suffix.lower() == ".toml":
            if section is None or document.keys() != {section}:
                raise ValueError(f"{path}: Expected exactly one TOML section {section!r}")
            document = document[section]
        yield path, document


def starter_missions(root, profiles, rewards_path, *, delivery_limits=None, continuation_rules=None):
    """Build the supported guide objectives for every mapped profession.

    Args:
        root: Mounted resource root.
        profiles: Parsed scenes in launch order.
        rewards_path: One file or a list of disjoint fixed rewards indexed by numeric bonus ID.
        delivery_limits: Optional reviewed limits for same-guide continuations.
        continuation_rules: Optional validated rules indexed by limit or explicit mission selector.

    Returns:
        Starting quests, reviewed deliveries and scene copies containing their guides.

    Raises:
        ValueError: A mission, reward, guide or scene is ambiguous or unsupported.
    """
    if root is None:
        raise ValueError("Starter missions require a profession CDN root")
    rewards = {}
    for path, entries in mission_documents(rewards_path, section="rewards"):
        if not isinstance(entries, dict):
            raise ValueError("Expected fixed starter rewards keyed by bonus ID")
        for bonus, reward in entries.items():
            if not bonus.isdecimal() or int(bonus) <= 0:
                raise ValueError(f"Invalid starter bonus ID {bonus!r} in {path}")
            canonical = str(int(bonus))
            if canonical in rewards:
                raise ValueError(f"Duplicate starter bonus IDs in {path}: {[canonical]}")
            rewards[canonical] = reward
    cities = {p.class_id: p for p in profiles if p.start_professions}
    origins = {job: city for city, p in cities.items() for job in p.start_professions}
    jobs = localized_rows(root, "ProfessionConfig_Com", origins.keys(), ("XinShouMisId",))
    ids = {int(row["XinShouMisId"]) for row in jobs.values()}
    base = localized_rows(root, "MisBase", ids, ("MisType", "LogicType", "IsClientMis", "BonusID"))
    placements = localized_rows(
        root,
        "MisDictionary",
        ids,
        (
            "ComitNpcSceneID",
            "ComitNpcDataID",
            "ComitPosX",
            "ComitPosY",
            "ComitPosZ",
            "TarNpcSceneID0",
            "TarPosX0",
            "TarPosY0",
            "TarPosZ0",
        ),
    )
    npc_ids = {int(row["ComitNpcDataID"]) for row in placements.values()}
    actors = localized_rows(root, "NpcAttr", npc_ids, ("Level", "ForceId", "DialogRadius"))
    missions = {}
    for job, city in origins.items():
        key = int(jobs[job]["XinShouMisId"])
        record, placement = base[key], placements[key]
        if (record["MisType"], record["LogicType"], record["IsClientMis"]) != ("2", "5", "0"):
            raise ValueError(f"Unsupported starter objective {key}")
        if any(int(placement[column]) != city for column in ("ComitNpcSceneID", "TarNpcSceneID0")):
            raise ValueError(f"Starter mission {key} does not belong to map {city}")
        reward = fixed_reward(rewards, record, key)
        data_id = int(placement["ComitNpcDataID"])
        npc = actors[data_id]
        location = [float(placement["ComitPos" + axis]) for axis in "XYZ"]
        target = [float(placement[f"TarPos{axis}0"]) for axis in "XYZ"]
        scene = cities[city]
        ground = scene.ground
        if ground is not None:
            target = grounded_objective(key, city, target, ground)
        guides = [actor for actor in scene.npcs if actor.data_id == data_id]
        if not guides:
            guide = SceneNpc(
                server_id=2_000_000 + data_id,
                data_id=data_id,
                position=tuple(location),
                level=int(npc["Level"]),
                force=int(npc["ForceId"]),
            )
            if any(actor.server_id == guide.server_id for actor in scene.npcs):
                raise ValueError(f"Duplicate starter guide instance on map {city}")
            cities[city] = replace(scene, npcs=(*scene.npcs, guide))
        elif len(guides) != 1 or list(guides[0].position) != location:
            raise ValueError(f"Ambiguous starter guide {data_id} on map {city}")
        mission = missions.setdefault(
            key,
            dict(
                mission_id=key,
                scene_class=city,
                start_professions=[],
                prerequisite_id=None,
                npc=None,
                turn_in_npc=dict(data_id=data_id, position=location, radius=float(npc["DialogRadius"])),
                action=dict(position=target, radius=0.5),
                **reward,
            ),
        )
        mission["start_professions"].append(job)
    quests = list(missions.values())
    if delivery_limits is not None:
        quests.extend(guide_deliveries(root, delivery_limits, rewards, missions, cities))
    scenes = [cities.get(scene.class_id, scene) for scene in profiles]
    if continuation_rules is not None:
        from pwm.config.mission_rules import load_continuations

        registered = {scene.class_id: scene for scene in scenes}
        if len(registered) != len(scenes):
            raise ValueError("Duplicate scene class for authored mission rules")
        quests.extend(load_continuations(root, continuation_rules, rewards, quests, registered))
        scenes = list(registered.values())
    title_missions = {quest["title_id"]: quest["mission_id"] for quest in quests if "title_id" in quest}
    if title_missions:
        titles = localized_rows(root, "TitleData", set(title_missions), ("Class", "OwnerTime"))
        for title_id, title in titles.items():
            if (title["Class"], title["OwnerTime"]) != ("0", "-1"):
                raise ValueError(
                    f"Mission {title_missions[title_id]} title {title_id} must be a permanent system title"
                )
    return quests, scenes


def fixed_reward(rewards, record, key):
    """Select the local amounts referenced by one mounted bonus.

    Args:
        rewards: Local reward profiles indexed by canonical decimal bonus IDs.
        record: Source fields for the current mission.
        key: Mission ID for the error report.

    Returns:
        The authored fixed rewards to validate with the assembled chain.

    Raises:
        ValueError: A referenced reward is missing or invalid.
    """
    bonus = record["BonusID"]
    if not bonus.isdecimal() or int(bonus) <= 0:
        raise ValueError(f"Missing bonus reference for mission {key}")
    bonus = str(int(bonus))
    reward = rewards.get(bonus)
    if not isinstance(reward, dict) or not {"experience", "silver"} <= reward.keys() <= {
        "experience",
        "silver",
        "skill_soul",
        "items",
        "profession_items",
        "title_id",
    }:
        raise ValueError(f"Missing or invalid reward for mission {key} (bonus ID {bonus})")
    if "title_id" in reward and not positive_item_integer(reward["title_id"]):
        raise ValueError(f"Invalid title award for mission {key}")
    return reward


def guide_contact(key, placement, parents, cities):
    """Resolve a single guide shared by all eligible predecessors.

    A source can store a slightly different contact height for the same
    actor. Require matching horizontal coordinates and a supported step
    between heights before using that contact for a new objective.

    Args:
        key: Mission ID for diagnostics.
        placement: Numeric fields from the localized mission dictionary.
        parents: Earlier missions that unlock this delivery.
        cities: Starting scenes with their registered guides.

    Returns:
        Scene ID and contact profile including the guide's dialogue radius.

    Raises:
        ValueError: The route needs a new actor, another map or an unsupported contact.
    """
    contacts = {
        (
            int(placement[prefix + "NpcSceneID" + suffix]),
            int(placement[prefix + "NpcDataID" + suffix]),
            tuple(float(placement[prefix + "Pos" + axis + suffix]) for axis in "XYZ"),
        )
        for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0"))
    }
    if len(contacts) != 1 or any(int(placement[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0")):
        raise ValueError(f"Expected a single ground contact for guide delivery {key}")
    city, actor, position = contacts.pop()
    scene = cities.get(city)
    if scene is None or any(parent["scene_class"] != city for parent in parents):
        raise ValueError(f"Unexpected map for guide delivery {key}")
    radii = set()
    for parent in parents:
        previous = parent.get("turn_in_npc", parent["npc"])
        if previous is None or previous["data_id"] != actor:
            raise ValueError(f"Unexpected guide for delivery {key}")
        radii.add(previous["radius"])
        origin = tuple(previous["position"])
        if (
            origin[::2] != position[::2]
            or scene.ground is None
            or not scene.ground.supports_grounded_move(origin, position)
            or not scene.accepts_move(origin, position)
        ):
            raise ValueError(f"Guide contact changed for delivery {key}")
    if len(radii) != 1:
        raise ValueError(f"Ambiguous guide radius for delivery {key}")
    return city, dict(data_id=actor, position=list(position), radius=radii.pop())


def delivery_rules(root, limits, starters):
    """Match reviewed admission conditions to a unique incoming mission graph.

    A source successor alone does not determine eligibility. Only reviewed
    ground deliveries with a single unconditional branch are supported.

    Args:
        root: Mounted table directory.
        limits: Positive rule IDs reviewed by the operator.
        starters: Already registered root missions.

    Returns:
        Incoming predecessor IDs and localized rule rows for each delivery.

    Raises:
        ValueError: A limit, rule, mission type or incoming route is ambiguous.
    """
    if not limits or any(type(limit) is not int or limit <= 0 for limit in limits) or len(set(limits)) != len(limits):
        raise ValueError("Expected distinct positive guide delivery limits")
    catalog = read_mission_links(root)
    rows = read_mission_server_rows(root)
    selected = set(limits)
    rules = {key: int(row["LimitID"]) for key, row in rows.items() if int(row["LimitID"]) in selected}
    if set(rules.values()) != selected or len(rules) != len(selected) or rules.keys() & starters.keys():
        raise ValueError("Missing or ambiguous guide delivery limits")
    incoming = unconditional_predecessors(catalog, rules, "guide delivery")
    for key in incoming:
        client, _, kind = catalog[key]
        row = rows[key]
        if (
            client
            or kind != (2, 3)
            or int(row["LogicID0"]) <= 0
            or any(int(row[field]) > 0 for field in ("LogicID1", "LogicID2", "ScriptID", "EventTriggerID"))
            or int(row["AutoAccept"])
            or int(row["AutoComit"])
            or row["IsCanAbandon"] not in ("0", "1")
        ):
            raise ValueError(f"Unsupported guide delivery {key}")
    return incoming, rows


def guide_deliveries(root, limits, rewards, missions, cities):
    """Load reviewed predecessor-only deliveries using the mounted mission graph.

    Review permits any one of the recorded predecessor missions. Construct
    them first, so each continuation can reuse a validated contact.

    Args:
        root: Mounted table directory.
        limits: Reviewed admission rule references, independent of mission IDs.
        rewards: Fixed amounts keyed by the mounted bonus reference.
        missions: Already loaded starter missions by ID.
        cities: Starting scenes with registered guides.

    Returns:
        Additional mission profiles in prerequisite order.

    Raises:
        ValueError: The sources disagree, a condition is ambiguous or a reward is missing.
    """
    incoming, rows = delivery_rules(root, limits, missions)
    locations = read_mission_contacts(root, incoming.keys())
    resolved = dict(missions)
    deliveries = []
    for key in TopologicalSorter(incoming).static_order():
        if key in missions:
            continue
        if key not in incoming or not incoming[key]:
            raise ValueError(f"Missing prerequisite route for guide delivery {key}")
        previous = sorted(incoming[key])
        city, guide = guide_contact(key, locations[key], [resolved[p] for p in previous], cities)
        delivery = dict(
            mission_id=key,
            scene_class=city,
            prerequisite_any_of=previous,
            npc=guide,
            action=dict(position=guide["position"], radius=0.5, allow_npc_talk=True),
            can_abandon=rows[key]["IsCanAbandon"] == "1",
            **fixed_reward(rewards, rows[key], key),
        )
        resolved[key] = delivery
        deliveries.append(delivery)
    return deliveries


def grounded_objective(key, city, point, ground):
    """Correct a slightly stale objective height on a single supported surface.

    Args:
        key: Quest ID used in diagnostics.
        city: Scene ID used in diagnostics.
        point: Mounted objective coordinates.
        ground: Navigation grid in the objective scene.

    Returns:
        The mounted coordinates or corrected coordinates on one unconditional surface.

    Raises:
        ValueError: The objective is too far from a surface or ambiguous.
    """
    if ground.on_surface(point):
        return list(point)
    x, y, z = point
    heights = set(ground.surfaces_at(x, z))
    if len(heights) != 1 or not abs(y - min(heights)) <= 2 * ground.step:
        raise ValueError(f"Unreachable mission objective {key} on map {city}")
    return list(ground.resolve_entry((x, min(heights), z)))
