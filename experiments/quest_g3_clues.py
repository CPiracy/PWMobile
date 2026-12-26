"""Bind the G3 Crucible quests to distinct native ingredients and client receipts."""

from dataclasses import replace
from math import dist

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_exorcism import pickup_step
from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_pickups import load_pickup_prerequisites
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MissionArea

LOGIC_TYPES = {"action": 14, "static_pickup": 9, "mounted_pickups": 9, "acknowledgement": 21}


def verify_clues(tables, specs):
    """Match the native branch graph, objective references and known recipe items.

    Args:
        tables: Matching native numeric mission catalogs.
        specs: Reviewed clue routes and recipe requirements.

    Raises:
        ValueError: A predecessor, action or recognized ingredient is absent.
    """
    base, limit, bonus = (tables[key] for key in ("MisBase", "MisLimit", "MisBonus"))
    for spec in specs:
        key = spec["mission_id"]
        branch = [*spec["steps"], {"id": key, "logic": [key * 10], "kind": "report"}]
        prior = spec["predecessor"]
        for step in branch:
            meta = base[step["id"]]
            rule = limit[meta["m_LimitID"]]
            if (
                prior not in rule["m_PreMisIDOr"]
                or [entry for entry in meta["m_LogicID"] if entry > 0] != step["logic"]
                or meta["m_LogicType"] != LOGIC_TYPES.get(step["kind"], 4)
                or rule["m_LowLevel"] != spec["min_level"]
            ):
                raise ValueError(f"Native clue step {step['id']} differs from its proposed requirements")
            if step["kind"] == "action":
                check_action(tables["MisAction"][step["logic"][0]], spec["scene_class"], step)
            elif step["kind"] == "static_pickup":
                action = tables["MisPickItem"][step["logic"][0]]
                if (action["m_TarSceneID"], action["m_TarIndex"]) != (spec["scene_class"], step["group"]):
                    raise ValueError("The hidden second clue points to a different mounted pickup")
            elif step["kind"] == "acknowledgement" and step["logic"][0] in tables["MisQA"]:
                raise ValueError("The mounted question now provides an actual QA row")
            prior = step["id"]
        rewards = [bonus[base[item]["m_BonusID"]] for item in (spec["predecessor"], *(entry["id"] for entry in branch))]
        native = {item for row in rewards for field in ("m_ToolID", "m_ProItemID") for item in row[field] if item > 0}
        if key == 2995:
            native.add(1105)
        if not set(spec["ingredients"]) <= native:
            raise ValueError(f"Native materials disagree with the recipe for {key}")
        payout = rewards[-1]
        if ("title" in spec and spec["title"] != payout["m_TitleID"]) or (
            "reward" in spec and spec["reward"] not in payout["m_ToolID"]
        ):
            raise ValueError(f"Native clue reward {key} has a different identity")


def check_action(action, scene, spec):
    """Verify one timed client action against its observed location and duration.

    Args:
        action: Numeric native action record.
        scene: Scene ID expected to host its target.
        spec: Authored target coordinates and operation seconds.

    Raises:
        ValueError: The native action describes a different map, position or timing.
    """
    if (action["m_TarSceneID"], action["m_TarPosRadius"], action["m_ActionTime"]) != (
        scene,
        2,
        spec["seconds"],
    ) or dist(tuple(action[f"m_TarPos{axis}"] for axis in "XYZ"), spec["position"]) > 0.0001:
        raise ValueError(f"Client action {spec['id']} differs from its checked ground position")


def clue_contacts(root, scene, spec, actors):
    """Resolve the investigator and final recipient without moving a mounted contact.

    Args:
        root: Client resource directory containing mission and NPC tables.
        scene: Existing public map for the clue route.
        spec: Review of expected NPCs and their positions.
        actors: New public actors loaded in that map by previous build steps.

    Returns:
        Resolved offer and recipient contact fields.

    Raises:
        ValueError: A mounted NPC or contact position conflicts with the policy.
    """
    row = localized_rows(
        root,
        "MisDictionary",
        {spec["mission_id"]},
        [
            f"{prefix}{column}"
            for prefix in ("Acept", "Comit")
            for column in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
        ],
    )[spec["mission_id"]]
    result = []
    attrs = localized_rows(root, "NpcAttr", {spec["giver"], spec["recipient"]}, ("Level", "ForceId", "DialogRadius"))
    for prefix, field in (("Acept", "giver"), ("Comit", "recipient")):
        data, point = spec[field], spec[f"{field}_position"]
        if (
            int(row[f"{prefix}NpcDataID"]) != data
            or int(row[f"{prefix}NpcSceneID"]) != scene.class_id
            or [float(row[f"{prefix}Pos{axis}"]) for axis in "XYZ"] != point
        ):
            raise ValueError(f"Native clue contact {data} differs")
        current = [npc for npc in (*scene.npcs, *actors) if npc.data_id == data]
        grounded = scene.ground.resolve_entry(spec.get("grounded_contact", point))
        attr = attrs[data]
        if int(attr["ForceId"]) != 1 or scene.ground.in_water(grounded):
            raise ValueError(f"Clue contact {data} requires a peaceful public location")
        if not current:
            if any(npc.server_id == data for npc in (*scene.npcs, *actors)):
                raise ValueError(f"Clue contact {data} overlaps a configured actor ID")
            actors.append(SceneNpc(data, data, grounded, int(attr["Level"]), 1))
        elif len(current) == 1 and dist(current[0].position, grounded) < 0.1:
            grounded = current[0].position
        else:
            raise ValueError(f"Clue contact {data} disagrees with a mounted actor")
        result.append({"data_id": data, "position": list(grounded), "radius": float(attr["DialogRadius"])})
    return result


def clue_steps(root, scene, spec, giver):
    """Compile the reviewed action groups into ordered local collectible receipts.

    Args:
        root: Client resource directory containing original pickup groups.
        scene: Checked public ground or swim map.
        spec: Authored step order and exact mounted IDs.
        giver: Grounded NPC at the source of the route.

    Returns:
        Ordered receipt configurations for the following visible quest.
    """
    chain = []
    for step in spec["steps"]:
        key, kind = step["id"], step["kind"]
        if kind == "mounted_pickups":
            record = load_pickup_prerequisites(root, {key: (1, 1)})[key]
            chain.append(dict(record, confirm_after_contact=True))
            continue
        if kind == "action":
            point, seconds, logic = step["position"], step["seconds"], step["logic"][0]
        elif kind == "static_pickup":
            logic = step["object_id"]
            cols = ("SceneID", "Index", "MissionID", "PosX", "PosY", "PosZ", "PickUpRadius", "PickUpTime", "ActionId")
            native = localized_rows(root, "PickItems", {logic}, cols)[logic]
            if tuple(int(native[f]) for f in ("SceneID", "Index", "MissionID", "PickUpRadius", "ActionId")) != (
                scene.class_id,
                step["group"],
                -1,
                2,
                20,
            ):
                raise ValueError("The second clue no longer mounts the reviewed PickItems object")
            point = [float(native[f"Pos{axis}"]) for axis in "XYZ"]
            seconds = float(native["PickUpTime"])
        else:
            point, seconds, logic = giver["position"], 1, step["logic"][0]
        chain.append(
            pickup_step(
                key,
                scene.class_id,
                [{"position": list(point), "radius": 2, "seconds": seconds, "logic_id": logic}],
            )
        )
    return chain


def mount_clues(root, specs, scenes, profiles, actors):
    """Install verified clue hand-ins with actual item assembly and source actions.

    Args:
        root: Mounted client resource directory.
        specs: Three ordinary Crucible route policies.
        scenes: Existing world scenes by ID.
        profiles: Editable world profiles including the optional swim setting.
        actors: New public actors grouped by scene, updated by this operation.

    Returns:
        New quest rows and all required bound item IDs.
    """
    rows, catalog = [], set()
    for spec in specs:
        scene = scenes[spec["scene_class"]]
        if spec.get("swim"):
            if not scene.allow_pole_swim:
                document = next(
                    row for row in (profiles["scene"], *profiles["extra_scene"]) if row["class_id"] == scene.class_id
                )
                document["allow_pole_swim"] = True
                scene = replace(scene, allow_pole_swim=True)
        giver, recipient = clue_contacts(root, scene, spec, actors[scene.class_id])
        steps = clue_steps(root, scene, spec, giver)
        with cache_route_searches():
            point = scene.spawn
            for stage in steps:
                for target in stage["targets"]:
                    entry = target["objects"][0]
                    route = route_to(
                        scene,
                        point,
                        MissionArea(tuple(entry["position"]), entry["radius"]),
                        pickup=True,
                        max_positions=60_000,
                    )
                    point = route[-1] if route else point
            route_to(scene, point, MissionArea(tuple(recipient["position"]), recipient["radius"]), max_positions=60_000)
        materials = [{"item_id": key, "quantity": 1} for key in spec["ingredients"]]
        row = {
            "mission_id": spec["mission_id"],
            "prerequisite_id": spec["predecessor"],
            "scene_class": scene.class_id,
            "npc": giver,
            "turn_in_npc": recipient,
            "access": {"min_level": spec["min_level"]},
            "entry_items": materials,
            "pickup_chain": steps,
            "action": {
                "item_operation": {
                    "kind": "deliver",
                    "item_id": spec["product"],
                    "count": 1,
                    "source_id": recipient["data_id"],
                    "use_recipe": {"materials": materials},
                }
            },
        }
        catalog.update((*spec["ingredients"], spec["product"]))
        for key in ("experience", "silver", "skill_soul"):
            if key in spec:
                row[key] = spec[key]
        if "title" in spec:
            row["title_id"] = spec["title"]
        if "reward" in spec:
            row["items"] = [{"item_id": spec["reward"], "quantity": 1}]
            catalog.add(spec["reward"])
        rows.append(row)
    return rows, catalog
