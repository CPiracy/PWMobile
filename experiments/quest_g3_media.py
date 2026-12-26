"""Install the native Pneuma starter card and its earlier media lesson."""

from math import dist

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_exorcism import pickup_step
from pwm.config.mission_catalog import localized_rows, read_mission_contacts
from pwm.game.global_missions import MissionArea
from quest_g3_spirit import episode_contact


def verify_media(root, tables, spec):
    """Match both native chapters, action targets, persons and the starting card.

    Args:
        root: Client resource directory containing mission contacts and usable items.
        tables: Matching native numeric catalog.
        spec: Local training policies and original numeric references.

    Raises:
        ValueError: A native mission, action, actor or reward differs.
    """
    base, limit, bonus = (tables[key] for key in ("MisBase", "MisLimit", "MisBonus"))
    branches = (spec["gather_mission"], spec["convert_mission"], spec["mission_id"])
    predecessor = spec["predecessor"]
    for key, shape in zip(branches, ((12, 14), (12, 14), (12, 13)), strict=True):
        row = base[key]
        access = limit[row["m_LimitID"]]
        if (
            (row["m_MisType"], row["m_LogicType"]) != shape
            or predecessor not in access["m_PreMisIDOr"]
            or access["m_LowLevel"] != spec["min_level"]
        ):
            raise ValueError(f"Native media lesson {key} has a different quest link")
        predecessor = key
    for name, mission_id, positions in (
        ("gather_logic", branches[0], spec["native_gather"]),
        ("convert_logic", branches[1], spec["convert_sites"]),
    ):
        if base[mission_id]["m_LogicID"] != spec[name]:
            raise ValueError(f"Native media lesson {mission_id} refers to different actions")
        for key, position in zip(spec[name], positions, strict=True):
            action = tables["MisAction"][key]
            if (action["m_TarSceneID"], action["m_TarPosRadius"], action["m_ActionTime"]) != (
                spec["scene_class"],
                2,
                2,
            ) or dist(tuple(action[f"m_TarPos{axis}"] for axis in "XYZ"), position) > 0.0001:
                raise ValueError(f"Native media action {key} has different conditions")
    contact = read_mission_contacts(root, {branches[0]})[branches[0]]
    for prefix, field in (("Acept", "giver"), ("Comit", "recipient")):
        if (
            int(contact[f"{prefix}NpcDataID"]) != spec[field]
            or int(contact[f"{prefix}NpcSceneID"]) != spec["scene_class"]
            or [float(contact[f"{prefix}Pos{axis}"]) for axis in "XYZ"] != spec[f"{field}_position"]
        ):
            raise ValueError("The island contacts differ from their native data")
    card, shard = spec["card"], spec["card_shard"]
    items = localized_rows(root, "UsableItem", {card, shard}, ("ScriptId", "UseParamA", "UseParamB"))
    if (
        [tuple(int(items[key][column]) for column in ("ScriptId", "UseParamA", "UseParamB")) for key in (card, shard)]
        != [(291, spec["card_type"], 1), (292, spec["card_type"], 1)]
        or spec["snowfox"] not in bonus[base[branches[1]]["m_BonusID"]]["m_ToolID"]
        or bonus[base[branches[2]]["m_BonusID"]]["m_ToolID"] != [card, spec["soul_gem"]]
        or bonus[base[branches[2]]["m_BonusID"]]["m_ToolNum"] != [1, spec["soul_gem_count"]]
    ):
        raise ValueError("The native card, grade or lesson items differ")


def attach_media(root, spec, scenes, profiles, actors):
    """Add grounded travel to 93 and the gathering, conversion and card-use objectives.

    Args:
        root: Mounted client resource directory.
        spec: Verified island and card policies.
        scenes: Existing world scenes by ID.
        profiles: Editable world profiles, updated with forward and return Feitian routes.
        actors: New public actors by scene, updated with the native training contacts.

    Returns:
        New ordinary mission rows and the bound item IDs they require.
    """
    scene = scenes[spec["scene_class"]]
    hub = scenes[spec["hub"]]
    if scene.feitian_routes or any(route.destination_scene == scene.class_id for route in hub.feitian_routes):
        raise ValueError("The Pneuma island already has a different public route")
    exit_pos = scene.ground.resolve_entry(spec["return_portal"])
    portal = next(route.entrance for route in hub.feitian_routes if route.destination_scene == 11)
    city_profile, island_profile = (
        next(profile for profile in profiles["extra_scene"] if profile["class_id"] == key)
        for key in (hub.class_id, scene.class_id)
    )
    city_profile["feitian_routes"].append(
        {
            "destination_scene": scene.class_id,
            "source": list(portal.position),
            "radius": portal.radius,
            "destination": list(scene.spawn),
        }
    )
    island_profile["feitian_routes"] = [
        {"destination_scene": hub.class_id, "source": list(exit_pos), "radius": 1.0, "destination": list(hub.spawn)}
    ]
    contacts = []
    for field in ("giver", "recipient"):
        actor, contact = episode_contact(
            root, scene, {"actor": spec[field], "runtime_contact": spec[f"{field}_position"]}
        )
        actors[scene.class_id].append(actor)
        contacts.append(contact)
    with cache_route_searches():
        point = tuple(scene.spawn)
        for location in (*spec["gather_sites"], *spec["convert_sites"], spec["recipient_position"], exit_pos):
            route = route_to(
                scene, point, MissionArea(tuple(location), 2.0), pickup=True, dry_only=True, max_positions=20_000
            )
            point = route[-1] if route else point
    giv, rec = contacts
    materials = [{"item_id": key, "quantity": 1} for key in spec["materials"]]
    gather, convert, use = (spec[key] for key in ("gather_mission", "convert_mission", "mission_id"))
    stages = [
        pickup_step(
            mission,
            scene.class_id,
            [
                {"position": position, "radius": 2, "seconds": 2, "logic_id": key}
                for key, position in zip(spec[ids], spec[locations], strict=True)
            ],
        )
        for mission, ids, locations in (
            (gather, "gather_logic", "gather_sites"),
            (convert, "convert_logic", "convert_sites"),
        )
    ]
    prototype = {
        "scene_class": scene.class_id,
        "turn_in_npc": rec,
        "access": {"min_level": spec["min_level"]},
    }
    return [
        prototype
        | {
            "mission_id": gather,
            "prerequisite_id": spec["predecessor"],
            "npc": giv,
            "action": {"speak": True},
            "pickup_prerequisite": stages[0],
            "items": materials,
        },
        prototype
        | {
            "mission_id": use,
            "prerequisite_id": gather,
            "npc": rec,
            "unlock_function": 108,
            "unlock_function_min_level": spec["min_level"],
            "pickup_prerequisite": stages[1],
            "entry_items": [{"item_id": spec["card"], "quantity": 1}],
            "entry_cost": materials,
            "items": [
                {"item_id": spec["snowfox"], "quantity": 1},
                {"item_id": spec["soul_gem"], "quantity": spec["soul_gem_count"]},
            ],
            "action": {
                "item_operation": {
                    "kind": "pneuma_use",
                    "item_id": spec["card"],
                    "source_id": spec["card_type"],
                    "count": 1,
                }
            },
        },
    ], {*spec["materials"], spec["card"], spec["card_shard"], spec["snowfox"], spec["soul_gem"]}
