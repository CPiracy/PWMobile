"""Mount the Spirit Hall observation and Fallen Battlefield jade search."""

from acceptance_navigation import cache_route_searches, route_to
from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_destinations import mounted_ground
from pwm.game.global_game import SceneNpc, parse_scene
from pwm.game.global_missions import MissionArea


def verify_episodes(tables, pack):
    """Match the story timer and the entry and access rules for both private maps.

    Args:
        tables: Matching native numeric mission catalogs.
        pack: Reviewed local spirit and jade search policies.

    Raises:
        ValueError: A story link, entrance or timer differs from the mounted source.
    """
    base, limit, copy = (tables[key] for key in ("MisBase", "MisLimit", "MisCopyScene"))
    spirit = pack["spirit"]
    timer = base[spirit["timer"]]
    if (
        (timer["m_MisType"], timer["m_LogicType"]) != (3, 12)
        or spirit["prerequisite_id"] not in limit[timer["m_LimitID"]]["m_PreMisIDOr"]
        or limit[timer["m_LimitID"]]["m_LowLevel"] != spirit["min_level"]
        or tables["MisTimer"][timer["m_LogicID"][0]]["m_CountDownTime"] != spirit["seconds"]
    ):
        raise ValueError("The note timer disagrees with the mounted story")
    for spec in (spirit, pack["jade"]):
        mission = base[spec["mission_id"]]
        gate = limit[mission["m_LimitID"]]
        entry = copy[mission["m_LogicID"][0]]
        predecessor = spec.get("timer", spec["prerequisite_id"])
        if (
            (mission["m_MisType"], mission["m_LogicType"]) != (3, 7)
            or gate["m_LowLevel"] != spec["min_level"]
            or predecessor not in gate["m_PreMisIDOr"]
            or entry["m_SceneID"] != spec["copy_class"]
            or (entry["m_EnterSceneID"], entry["m_EnterNpcDataID"]) != (spec["source_scene"], spec["actor"])
            or any(
                abs(entry[f"m_EnterPos{axis}"] - value) > 0.0001
                for axis, value in zip("XYZ", spec["native_entry"], strict=True)
            )
        ):
            raise ValueError(f"Native episode {spec['mission_id']} differs from its verified route")


def episode_ground(root, key, kind, source, spawn):
    """Load an authorized scene grid and confirm its grounded entry point.

    Args:
        root: Client resource directory containing map references.
        key: Scene class to mount.
        kind: Required public or private scene class type.
        source: Native catalog source scene.
        spawn: Reviewed grounded XYZ position.

    Returns:
        A runtime scene definition with the checked local ground.
    """
    columns = ("Type", "SourceSceneClass", "CopySceneID", "ScenePolesInfo", "Entry_x", "Entry_y", "Entry_z")
    row = localized_rows(root, "SceneClass", {key}, columns)[key]
    if int(row["Type"]) != kind or int(row["SourceSceneClass"]) != source:
        raise ValueError(f"Scene {key} has a different native story placement")
    poles, ground = mounted_ground(root, row, key)
    position = ground.resolve_entry(spawn)
    if not ground.on_surface(position) or ground.in_water(position):
        raise ValueError(f"Scene {key} needs a checked dry arrival")
    return {
        "class_id": key,
        "ground_poles": str(poles),
        "require_ground_contact": True,
        "spawn": list(position),
        "move_speed": 5.0,
        "npcs": [],
    }


def episode_contact(root, scene, spec):
    """Place one native model at the locally reachable checked contact.

    Args:
        root: Client resource directory containing the NPC catalog.
        scene: Loaded public source in which the NPC is needed.
        spec: Native actor and authored ground hint for that episode.

    Returns:
        The actor definition and the separate mission contact record.
    """
    data = spec["actor"]
    attr = localized_rows(root, "NpcAttr", {data}, ("Level", "ForceId", "DialogRadius"))[data]
    point = scene.ground.resolve_entry(spec["runtime_contact"])
    radius = float(attr["DialogRadius"])
    if int(attr["ForceId"]) != 1 or scene.ground.in_water(point):
        raise ValueError(f"Episode actor {data} requires a peaceful public site")
    if any(npc.server_id == data or npc.data_id == data for npc in scene.npcs):
        raise ValueError(f"Episode contact {data} is already in use")
    route_to(scene, scene.spawn, MissionArea(point, radius), dry_only=True, max_positions=40_000)
    return SceneNpc(data, data, point, int(attr["Level"]), 1), {
        "position": list(point),
        "data_id": data,
        "radius": radius,
    }


def episode_scene(root, spec, contact, professions, *, item=None):
    """Create one role-owned story instance with independently checked interactions.

    Args:
        root: Client resource directory containing the original terrain.
        spec: Private route, prerequisites and grounded observation points.
        contact: Resolved public mission giver and return location.
        professions: Ordinary playable professions admitted to the story room.
        item: Optional bound item consumed at the first trace.

    Returns:
        An ordinary mission rule and its separate personal scene profile.
    """
    key, scene = spec["mission_id"], spec["copy_class"]
    layout = episode_ground(root, scene, 2, spec["catalog_source"], spec["private_spawn"])
    layout.update(
        personal_copy=True, environment_id=1, exit_to=spec["source_scene"], safe_point_fallback=layout["spawn"]
    )
    room = parse_scene(layout)
    previous = room.spawn
    events = []
    for hint in spec["private_stops"]:
        point = room.ground.resolve_entry(hint)
        area = MissionArea(point, 0.65)
        walk = route_to(room, previous, area, dry_only=True, require_step=True)
        previous = walk[-1]
        events.append({"interaction": {"position": list(point), "radius": area.radius}})
    if item is not None:
        events[0]["consume_item"] = {"item_id": item, "quantity": 1}
    row = {
        "mission_id": key,
        "prerequisite_id": spec.get("timer", spec["prerequisite_id"]),
        "scene_class": spec["source_scene"],
        "npc": contact,
        "turn_in_npc": contact,
        "action": {
            "copy_scene": {
                "scene_class": scene,
                "professions": professions,
                "min_level": spec["min_level"],
                "excluded_missions": [],
                "return_position": contact["position"],
                "enter_on_accept": False,
                "events": events,
            }
        },
    }
    if item is not None:
        row["entry_items"] = [{"item_id": item, "quantity": 1}]
    return row, layout


def mount_episodes(root, pack, scenes, professions, profiles, actors, sales):
    """Add the native Fallen Battlefield, Spirit Hall and the note-triggered timer.

    Args:
        root: Mounted client directory with scene definitions and terrain.
        pack: Local spirit and jade quest operations.
        scenes: Existing world scenes by class.
        professions: Character professions admitted to both personal episodes.
        profiles: Editable world profiles, updated with new scene rows and public travel.
        actors: New actors grouped by public scene.
        sales: Existing authored vendor entries keyed by shop slot.

    Returns:
        New ordinary mission rows and the bound item IDs required by this episode pair.
    """
    spirit, jade = (pack[key] for key in ("spirit", "jade"))
    used = {spirit["copy_class"], jade["copy_class"], jade["source_scene"]}
    if len(used) != 3 or used & scenes.keys() or str(spirit["shop_slot"]) in sales:
        raise ValueError("Episode profiles require new scene classes and a free note supply slot")
    with cache_route_searches():
        battlefield = episode_ground(root, jade["source_scene"], 1, jade["catalog_source"], jade["public_spawn"])
        battlefield_model = parse_scene(battlefield)
        hub = scenes[jade["public_hub"]]
        entrance = next(route.entrance for route in hub.feitian_routes if route.destination_scene == 6)
        portal = battlefield_model.ground.resolve_entry(jade["public_return"])
        route_to(battlefield_model, battlefield_model.spawn, MissionArea(portal, 1.0), dry_only=True, require_step=True)
        battlefield["feitian_routes"] = [
            {"destination_scene": hub.class_id, "source": list(portal), "radius": 1.0, "destination": list(hub.spawn)}
        ]
        actor, contact = episode_contact(root, battlefield_model, jade)
        battlefield["npcs"].append(
            {
                "server_id": actor.server_id,
                "data_id": actor.data_id,
                "position": list(actor.position),
                "level": actor.level,
                "force": actor.force,
            }
        )
        public_hub = next(row for row in profiles["extra_scene"] if row["class_id"] == hub.class_id)
        public_hub["feitian_routes"].append(
            {
                "destination_scene": jade["source_scene"],
                "source": list(entrance.position),
                "radius": entrance.radius,
                "destination": list(battlefield_model.spawn),
            }
        )
        jade_row, jade_room = episode_scene(root, jade, contact, professions, item=jade["item_id"])
        actor, contact = episode_contact(root, scenes[spirit["source_scene"]], spirit)
        actors[spirit["source_scene"]].append(actor)
        spirit_row, spirit_room = episode_scene(root, spirit, contact, professions)
    profiles["extra_scene"].extend((battlefield, jade_room, spirit_room))
    sales[str(spirit["shop_slot"])] = {
        "id": spirit["note"],
        "quantity": 1,
        "currency": 0,
        "price": spirit["shop_price"],
    }
    timer = {
        "mission_id": spirit["timer"],
        "prerequisite_id": spirit["prerequisite_id"],
        "scene_class": spirit["source_scene"],
        "npc": contact,
        "turn_in_npc": contact,
        "access": {"min_level": spirit["min_level"]},
        "action": {"countdown_seconds": spirit["seconds"]},
        "timer_item": spirit["note"],
    }
    return [timer, spirit_row, jade_row], (spirit["note"], jade["item_id"])
