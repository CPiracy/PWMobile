"""Install native purchase and food delivery rules into a new local quest profile."""

import argparse
import csv
import json
import os
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_collection_choice import localized_item
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_exorcism import pickup_step
from attach_quest_middle_reports import public_destinations
from audit_mission_limits import load_tables
from prepare_mounted_copy_scene import copy_scene_profile
from prepare_quest_world import reference, relocate_document
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_contacts
from pwm.config.world import read_quest_profile
from pwm.game.global_craft import parse_craft
from pwm.game.global_game import SceneNpc, parse_scene
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MissionArea,
    parse_missions,
    register_copy_route,
    validate_item_operation_sources,
    validate_mission_rewards,
    validate_pickup_scene,
)
from pwm.game.global_shop import parse_shop
from quest_g3_clues import mount_clues, verify_clues
from quest_g3_media import attach_media, verify_media
from quest_g3_spirit import mount_episodes, verify_episodes

DEFAULT_PACK = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-supplies.toml"
PUBLIC_RULES = ("purchase", "delivery", "note", "cooking", "water")
TRAINING = ("forge", "elixir")
WORKSHOPS = ("cooking", "water")
WORKSHOP_FOLLOWUPS = {3243: (3244, 3242), 3304: (3305, 3300)}


def attach_rows(base, pack, contacts, workplaces, professions):
    """Add the purchase and food delivery to the existing quest history.

    Args:
        base: Existing ordinary quest rows in dependency order.
        pack: Reviewed costs, minimum level and supply rules.
        contacts: Grounded NPC fields keyed by mission ID.
        workplaces: Validated private workstation positions keyed by mission.
        professions: Ordinary character professions supported by the world.

    Returns:
        Ordered quest definitions with explicit contact and action fields.

    Raises:
        ValueError: A new ID is already present or a required predecessor is missing.
    """
    prior = {row["mission_id"] for row in base}
    specs = [pack[name] for name in PUBLIC_RULES]
    if prior.intersection(spec["mission_id"] for spec in specs) or any(
        spec.get("predecessor") not in prior for spec in specs[1:]
    ):
        raise ValueError("The item rules require new quest IDs and their mounted predecessors")
    rows = []
    for spec in specs:
        mission = spec["mission_id"]
        row = {
            "mission_id": mission,
            "prerequisite_id": spec.get("predecessor"),
            "scene_class": spec["contact"]["scene_class"],
            "npc": contacts[mission],
            "turn_in_npc": contacts[mission],
        }
        if "min_level" in spec:
            row["access"] = {"min_level": spec["min_level"]}
        rows.append(row)
    purchase, delivery, note = specs[:3]
    rows[0].update(
        items=[{"item_id": purchase["item_id"], "quantity": 1}],
        action={"pay_silver": purchase["price"]},
    )
    rows[1]["action"] = {
        "item_operation": {
            "kind": "deliver",
            "item_id": delivery["item_id"],
            "count": delivery["count"],
            "source_id": delivery["contact"]["data_id"],
        }
    }
    pages = [{"item_id": item, "quantity": 1} for item in note["pages"]]
    rows[2].update(
        entry_items=pages,
        items=[{"item_id": note["reward"], "quantity": 1}],
        action={
            "item_operation": {
                "kind": "deliver",
                "item_id": note["item_id"],
                "count": 1,
                "source_id": note["contact"]["data_id"],
                "use_recipe": {"trigger_item": note["trigger_item"], "materials": pages},
            }
        },
    )
    for row, spec in zip(rows[3:], specs[3:], strict=True):
        recipe = spec["recipe"]
        row.update(
            entry_items=[{"item_id": recipe["material"], "quantity": recipe["quantity"]}],
            experience=spec["experience"],
            silver=spec["silver"],
            action={
                "copy_scene": {
                    "scene_class": spec["copy_class"],
                    "professions": professions,
                    "min_level": spec["min_level"],
                    "excluded_missions": [],
                    "return_position": row["npc"]["position"],
                    "events": [
                        {
                            "interaction": {"position": list(workplaces[row["mission_id"]]), "radius": 1.0},
                            "recipe": recipe,
                        }
                    ],
                    "enter_on_accept": False,
                }
            },
        )
    return [*base, *rows]


def check_contacts(root, pack, scenes):
    """Resolve the scheduled NPCs against the client mission contact and ground.

    Args:
        root: Mounted client resource directory.
        pack: Local purchase and delivery rules.
        scenes: Mounted scene profiles keyed by class.

    Returns:
        Contact fields keyed by mission ID and missing actors grouped by scene.

    Raises:
        ValueError: A native contact differs, is unavailable or has conflicting placement.
    """
    specs = [pack[key] for key in (*PUBLIC_RULES, *TRAINING)]
    refs = read_mission_contacts(
        root, {spec["mission_id"] for spec in specs if spec["contact"].get("native_fields", True)}
    )
    attrs = localized_rows(
        root,
        "NpcAttr",
        {spec["contact"]["data_id"] for spec in specs},
        ("Level", "ForceId", "DialogRadius"),
    )
    added, contacts = defaultdict(list), {}
    with cache_route_searches():
        for spec in specs:
            key, contact = spec["mission_id"], spec["contact"]
            scene_id, data = contact["scene_class"], contact["data_id"]
            resource = refs.get(key)
            if any(
                (int(resource[f"{kind}NpcSceneID"]), int(resource[f"{kind}NpcDataID"])) != (scene_id, data)
                or any(
                    float(resource[f"{kind}Pos{axis}"]) != value
                    for axis, value in zip("XYZ", contact["position"], strict=True)
                )
                for kind in contact.get("native_fields", ("Acept", "Comit"))
            ):
                raise ValueError(f"Native quest contact {key} disagrees with the policy")
            attr = attrs[data]
            scene = scenes[scene_id]
            point = scene.ground.resolve_entry(contact.get("runtime_position", contact["position"]))
            radius = float(attr["DialogRadius"])
            if int(attr["ForceId"]) != 1 or not scene.supports_public_return or scene.ground.in_water(point):
                raise ValueError(f"Quest contact {key} requires a peaceful actor on public dry ground")
            route_to(scene, scene.spawn, MissionArea(point, radius), dry_only=True, max_positions=40_000)
            existing = [actor for actor in scene.npcs if actor.data_id == data]
            if len(existing) > 1 or any(
                any(abs(a - b) >= 0.1 for a, b in zip(actor.position, point, strict=True)) for actor in existing
            ):
                raise ValueError(f"Quest contact {key} conflicts with an existing actor")
            if existing:
                point = existing[0].position
            else:
                if any(actor.server_id == data for local in scenes.values() for actor in local.npcs):
                    raise ValueError(f"Quest contact {key} conflicts with an existing actor ID")
                added[scene_id].append(SceneNpc(data, data, point, int(attr["Level"]), 1))
            contacts[key] = {"data_id": data, "position": list(point), "radius": radius}
    return contacts, added


def check_native(root, pack, apk, schema):
    """Verify the identified quest, shoal and recipe rules against the mounted version.

    Args:
        root: Mounted Global client resource directory.
        pack: Reviewed local item supply policy.
        apk: Global package holding numeric source tables.
        schema: Matching numeric table fields.

    Raises:
        ValueError: The evidence for a price, contact, predecessor, material or result differs.
    """
    names = (
        "MisBase",
        "MisLimit",
        "MisBonus",
        "Gather",
        "GatherScenePos",
        "LifeSkillMaking",
        "MisCopyScene",
        "MisAction",
        "CraftsmanForgeFormula",
        "XianDanList",
        "SceneNpc",
        "MisTimer",
        "MisQA",
        "MisPickItem",
    )
    tables = {name: rows for name, (rows, _) in load_tables(apk, schema.read_text(encoding="utf-8-sig"), names).items()}
    buy, deliver, shoal, recipe = (pack[key] for key in ("purchase", "delivery", "shoal", "recipe"))
    purchase, delivery = (tables["MisBase"][spec["mission_id"]] for spec in (buy, deliver))
    limit = tables["MisLimit"][purchase["m_LimitID"]]
    bonus = tables["MisBonus"][purchase["m_BonusID"]]
    group = tables["GatherScenePos"][shoal["pos_id"]]
    fish = tables["Gather"][group["m_GatherId"]]
    cooking = tables["LifeSkillMaking"][recipe["item_id"]]
    dialog_id = buy["mission_id"] * 100 + 11
    english = root / "UpdateResPackage/ResData/EN/Table/MisDictionary_JD.txt"
    with english.with_name("MisDialog_JD.txt").open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        dialog = next(row for row in rows if row["Id"] == str(dialog_id))
    if (
        (purchase["m_MisType"], purchase["m_LogicType"]) != (1, 16)
        or (delivery["m_MisType"], delivery["m_LogicType"]) != (4, 4)
        or buy["absent_predecessor"] in tables["MisBase"]
        or buy["absent_predecessor"] not in limit["m_PreMisIDOr"]
        or limit["m_LowLevel"] != buy["min_level"]
        or (bonus["m_ToolID"][0], bonus["m_ToolNum"][0]) != (buy["item_id"], 1)
        or int(dialog["SpeakerID"]) != buy["contact"]["data_id"]
        or f"{buy['price']:,} Silver Coins" not in dialog["Content"]
        or deliver["predecessor"] not in tables["MisLimit"][delivery["m_LimitID"]]["m_PreMisIDOr"]
        or deliver["item_id"] != recipe["item_id"]
        or deliver["count"] != 4
        or not localized_item(english, deliver["mission_id"], deliver["item_id"])
        or group["m_SceneId"] != shoal["scene_class"]
        or [group[f"m_Pos{axis}"][shoal["index"]] for axis in "xyz"] != shoal["position"]
        or [fish[f"m_{key}"] for key in ("Produce", "Radius", "CostActiveValue", "NeedSkillLevel", "LifeSkillType")]
        != [shoal[key] for key in ("item_id", "radius", "vigor", "skill_level", "skill_type")]
        or [
            cooking[f"m_{key}"]
            for key in ("MaterialID", "MaterialNum", "CostActiveValue", "NeedSkillLevel", "BelongTypeID")
        ]
        != [recipe[key] for key in ("material_id", "material_quantity", "vigor", "skill_level", "skill_type")]
        or not (recipe["material_id"] == shoal["item_id"] == pack["supplier"]["offer"]["id"])
    ):
        raise ValueError("Mounted purchase, delivery, fish or recipe facts differ from the local policy")

    note = pack["note"]
    record = tables["MisBase"][note["mission_id"]]
    limits = tables["MisLimit"][record["m_LimitID"]]
    rewards = tables["MisBonus"][record["m_BonusID"]]["m_ToolID"]
    if (
        (record["m_MisType"], record["m_LogicType"]) != (4, 4)
        or limits["m_LowLevel"] != note["min_level"]
        or note["predecessor"] not in limits["m_PreMisIDOr"]
        or rewards != [note["reward"], note["deferred_mount_reward"]]
        or not localized_item(english, note["mission_id"], note["item_id"])
    ):
        raise ValueError("The Sherlock quest limits, required note or rewards differ")
    actions = localized_rows(root, "UsableItem", {*note["pages"], note["item_id"]}, ("ScriptId", "UseParamA"))
    if {entry["ScriptId"] for entry in actions.values()} != {"312"} or [
        int(actions[item]["UseParamA"]) for item in (*note["pages"], note["item_id"])
    ] != [3, 4, 5, 6, 2]:
        raise ValueError("The notebook pages do not belong to one mounted Crucible item family")
    for name in WORKSHOPS:
        verify_workshop(tables, pack[name])
    verify_garden(tables, pack["gardener"], english.with_name("MisDialog_JD.txt"))
    verify_training(tables, pack)
    verify_episodes(tables, pack)
    verify_clues(tables, pack["clues"])
    verify_media(root, tables, pack["media"])


def verify_workshop(tables, spec):
    """Match the native prerequisites and private entry to one workshop.

    Args:
        tables: Matching global numeric mission tables.
        spec: Local workshop access and entrance facts.

    Raises:
        ValueError: Mission limits, type or scene entry do not match.
    """
    base = tables["MisBase"][spec["mission_id"]]
    limits = tables["MisLimit"][base["m_LimitID"]]
    link = tables["MisCopyScene"][base["m_LogicID"][0]]
    contact = spec["contact"]
    if (
        (base["m_MisType"], base["m_LogicType"]) != (3, 7)
        or limits["m_LowLevel"] != spec["min_level"]
        or spec["predecessor"] not in limits["m_PreMisIDOr"]
        or [link[key] for key in ("m_SceneID", "m_EnterSceneID", "m_EnterNpcDataID")]
        != [spec["copy_class"], contact["scene_class"], contact["data_id"]]
        or any(
            abs(link[f"m_EnterPos{axis}"] - value) > 0.0001
            for axis, value in zip("XYZ", contact["position"], strict=True)
        )
    ):
        raise ValueError(f"Native workshop {spec['mission_id']} differs from the selected entrance")


def workshops(root, pack, scenes):
    """Mount the two role-owned grounded workspaces with checked return maps.

    Args:
        root: Client resource directory containing map terrain.
        pack: Reviewed recipe and scene rules.
        scenes: Mounted public and private scene profiles.

    Returns:
        New scene definitions and their grounded workstation positions.

    Raises:
        ValueError: A workspace class is occupied or not on accessible ground.
    """
    layouts, places = [], {}
    for name in WORKSHOPS:
        spec = pack[name]
        scene = spec["copy_class"]
        if scene in scenes or any(layout["class_id"] == scene for layout in layouts):
            raise ValueError(f"Private workspace {scene} is already in use")
        options = {
            "class_id": scene,
            "source_scene": spec["catalog_source"],
            "move_speed": 5.0,
            "environment_id": 1,
            "actors": [],
        }
        if "workstation" in spec:
            options["story_entry"] = spec["workstation"]
        layout = copy_scene_profile(root, options)
        layout.update(personal_copy=True, exit_to=spec["contact"]["scene_class"])
        room = parse_scene(layout)
        if not room.ground.on_surface(room.spawn) or room.ground.in_water(room.spawn):
            raise ValueError(f"Private workspace {scene} requires checked dry ground")
        layouts.append(layout)
        places[spec["mission_id"]] = room.spawn
    return layouts, places


def verify_garden(tables, spec, dialog_path):
    """Match both Gardener choices, site actions and the silver price.

    Args:
        tables: Matching native numeric mission records.
        spec: Local branch, contact and garden site policy.
        dialog_path: English dialogue with the explicit silver price.

    Raises:
        ValueError: A local branch, operation or exact native price differs.
    """
    refs = tables["MisBase"]
    for row in spec["routes"]:
        paid, timer = row["mission_id"], row["reset"]
        steps = (row["predecessor"], *row["client_stages"], paid, row["fertilize"], timer)
        if any(
            current not in tables["MisLimit"][refs[next_step]["m_LimitID"]]["m_PreMisIDOr"]
            for current, next_step in zip(steps, steps[1:])
        ):
            raise ValueError(f"Native Gardener branch {paid} has a different prerequisite order")
        ids = (*row["client_stages"], row["fertilize"])
        logic = (*row["logic_ids"], row["fertilize_logic"])
        places = (spec["field"], spec["river"], spec["field"], spec["field"])
        for mission, logic_id, point in zip(ids, logic, places, strict=True):
            record = tables["MisAction"][logic_id]
            if (
                refs[mission]["m_LogicID"][0] != logic_id
                or (record["m_TarSceneID"], record["m_TarPosRadius"], record["m_ActionTime"])
                != (spec["scene_class"], 2, 5)
                or any(
                    abs(record[f"m_TarPos{axis}"] - value) > 0.0001 for axis, value in zip("XYZ", point, strict=True)
                )
            ):
                raise ValueError(f"Native Gardener action {mission} differs from its site")
    with dialog_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        price = next(row for row in rows if row["Id"] == "291921")
    if (
        int(price["SpeakerID"]) != spec["merchant"]
        or spec["price"] != 5000
        or "five thousand Silver Coins" not in price["Content"]
    ):
        raise ValueError("The fertilizer price disagrees with the mounted conversation")


def garden_rows(base, effective, spec, scene, root, actors):
    """Require the chosen garden branch and its actual client actions before purchase.

    Args:
        base: Existing ordinary quest rows including both timers.
        effective: Loaded ordinary quests including separately authored choice outcomes.
        spec: Native points and authored fertilizer item.
        scene: Public garden city and its grounded travel options.
        root: Client resource directory with merchant attributes.
        actors: New public NPCs grouped by scene, updated if the seller is missing.

    Returns:
        New purchase rows and explicit replacements for both mounted reset quests.

    Raises:
        ValueError: The garden, seller or configured outcomes cannot be checked.
    """
    by_id = {row["mission_id"]: row for row in base}
    merchant_id = spec["merchant"]
    attr = localized_rows(root, "NpcAttr", {merchant_id}, ("Level", "ForceId", "DialogRadius"))[merchant_id]
    seller = scene.ground.resolve_entry(spec["sale"])
    if int(attr["ForceId"]) != 1 or scene.ground.in_water(seller):
        raise ValueError("The fertilizer seller requires a peaceful public contact")
    existing = [actor for actor in scene.npcs if actor.data_id == merchant_id]
    if not existing:
        if any(actor.server_id == merchant_id for actor in (*scene.npcs, *actors[scene.class_id])):
            raise ValueError("The fertilizer vendor would overwrite a configured actor")
        actors[scene.class_id].append(SceneNpc(merchant_id, merchant_id, seller, int(attr["Level"]), 1))
    elif len(existing) != 1 or existing[0].position != seller:
        raise ValueError("The mounted fertilizer vendor differs from the native site")
    sale = {"data_id": merchant_id, "position": list(seller), "radius": float(attr["DialogRadius"])}
    field, river = (tuple(spec[name]) for name in ("field", "river"))
    with cache_route_searches():
        current = scene.spawn
        for point, radius, pickup in (
            (field, 2, True),
            (river, 2, True),
            (field, 2, True),
            (tuple(scene.spawn), 1.0, False),
            (seller, sale["radius"], False),
        ):
            route = route_to(scene, current, MissionArea(point, radius), pickup=pickup, max_positions=40_000)
            current = route[-1] if route else current
    replacements = {}
    purchases = []
    carry = {"item_id": spec["fertilizer"], "quantity": 1}
    for path in spec["routes"]:
        start, key, reset = (path[field] for field in ("predecessor", "mission_id", "reset"))
        timer = by_id[reset]
        if timer.get("prerequisite_id") != start or timer["action"] != {"next_world_reset": True} or key in by_id:
            raise ValueError("Use the existing independently configured Gardener choice outcomes and reset rules")
        if effective[start].turn_in_npc.data_id != spec["grower"]:
            raise ValueError("The choice outcome and fertilizer offer must share the gardener")
        purchases.append(
            {
                "mission_id": key,
                "prerequisite_id": start,
                "npc": timer["npc"],
                "turn_in_npc": sale,
                "scene_class": scene.class_id,
                "items": [carry],
                "excluded_missions": [path["opposite_answer"], reset],
                "action": {"pay_silver": spec["price"]},
                "pickup_chain": [
                    garden_step(scene.class_id, client, logic, point)
                    for client, logic, point in zip(
                        path["client_stages"], path["logic_ids"], (field, river, field), strict=True
                    )
                ],
            }
        )
        replacements[reset] = dict(
            timer,
            prerequisite_id=key,
            pickup_prerequisite=garden_step(
                scene.class_id, path["fertilize"], path["fertilize_logic"], field, consume_item=carry
            ),
            legacy_admission={"prerequisite_id": start},
        )
    return purchases, replacements


def garden_step(scene_id, mission_id, logic_id, point, **effects):
    """Serialize one server-verified Gardener client action.

    Args:
        scene_id: Public scene where this point is mounted.
        mission_id: Client-only objective number.
        logic_id: Native action object ID.
        point: Native XYZ target.
        effects: Optional inventory change applied with the receipt.

    Returns:
        One completion-only pickup step using the native duration and radius.
    """
    return pickup_step(
        mission_id,
        scene_id,
        [{"position": list(point), "radius": 2, "seconds": 5, "logic_id": logic_id}],
        **effects,
    )


def verify_training(tables, pack):
    """Match the native starter items, accessory formula and initial elixir.

    Args:
        tables: Matching native numeric tutorial and item catalog tables.
        pack: Local training contact, loadout and payout definitions.

    Raises:
        ValueError: A local tutorial fact no longer matches the mount.
    """
    base, limit, bonus = (tables[key] for key in ("MisBase", "MisLimit", "MisBonus"))
    forge, elixir = (pack[key] for key in TRAINING)
    first, follow_up, equip = (base[key] for key in (forge["mission_id"], forge["follow_up"], elixir["mission_id"]))
    formula = tables["CraftsmanForgeFormula"][forge["formula_id"]]
    actor = tables["SceneNpc"][725]
    kit = {(item["item_id"], item["quantity"]) for item in forge["starter_kit"]}
    source_bonus = bonus[first["m_BonusID"]]
    if (
        (first["m_MisType"], first["m_LogicType"]) != (12, 3)
        or (follow_up["m_MisType"], follow_up["m_LogicType"]) != (12, 13)
        or (equip["m_MisType"], equip["m_LogicType"]) != (12, 13)
        or limit[first["m_LimitID"]]["m_LowLevel"] != forge["min_level"]
        or forge["mission_id"] not in limit[follow_up["m_LimitID"]]["m_PreMisIDOr"]
        or limit[equip["m_LimitID"]]["m_LowLevel"] != elixir["min_level"]
        or elixir["predecessor"] not in limit[equip["m_LimitID"]]["m_PreMisIDOr"]
        or elixir["item_id"] not in bonus[base[elixir["predecessor"]]["m_BonusID"]]["m_ToolID"]
        or elixir["item_id"] not in tables["XianDanList"][1]["m_ItemID"]
        or len(kit) != 3
        or not {
            *zip(source_bonus["m_ToolID"], source_bonus["m_ToolNum"], strict=True),
            *zip(source_bonus["m_ProItemID"], source_bonus["m_ProNum"], strict=True),
        }
        >= kit
        or formula["m_ShowItemId"] != forge["product"]
        or formula["m_MoneyCount"] != forge["silver"]
        or [(key, count) for key, count in zip(formula["m_StuffId"], formula["m_StuffCount"], strict=True) if key > 0]
        != [(item["item_id"], item["quantity"]) for item in forge["materials"]]
        or (actor["m_SceneID"], actor["m_DataID"]) != (forge["contact"]["scene_class"], forge["contact"]["data_id"])
        or [actor[f"m_Pos{axis}"] for axis in "XYZ"] != forge["contact"]["position"]
    ):
        raise ValueError("The native accessory or elixir tutorial facts differ")


def training_rows(pack, contacts, before):
    """Bind the two accessory lessons and the equip lesson to local trainers.

    Args:
        pack: Reviewed training item and recipe policy.
        contacts: Grounded training NPCs keyed by the native mission.
        before: Existing parsed mission rules and prerequisites.

    Returns:
        The first forge, its successor and the brew equipment objective.

    Raises:
        ValueError: A tutorial already exists or its earlier herbal lesson is missing.
    """
    forge, elixir = (pack[key] for key in TRAINING)
    key, follow_up, equip = forge["mission_id"], forge["follow_up"], elixir["mission_id"]
    if {key, follow_up, equip} & before.keys() or elixir["predecessor"] not in before:
        raise ValueError("Tutorial rules require new IDs and the mounted herb lesson")
    workshop = forge["contact"]["scene_class"]
    rule = {
        "mission_id": key,
        "prerequisite_id": None,
        "scene_class": workshop,
        "npc": contacts[key],
        "turn_in_npc": contacts[key],
        "access": {"min_level": forge["min_level"]},
        "action": {
            "item_operation": {
                "kind": "craft",
                "item_id": forge["product"],
                "source_id": forge["formula_id"],
                "scene_class": workshop,
                "count": 1,
                "count_by": "operations",
                "forge_recipe": {"materials": forge["materials"], "silver": forge["silver"]},
            }
        },
    }
    return [
        dict(rule, entry_items=forge["starter_kit"]),
        dict(
            rule,
            mission_id=follow_up,
            prerequisite_id=key,
            silver=forge["follow_up_silver"],
            skill_soul=forge["follow_up_skill_soul"],
        ),
        {
            "mission_id": equip,
            "prerequisite_id": elixir["predecessor"],
            "scene_class": elixir["contact"]["scene_class"],
            "npc": contacts[equip],
            "turn_in_npc": contacts[equip],
            "entry_items": [{"item_id": elixir["item_id"], "quantity": 1}],
            "access": {"min_level": elixir["min_level"]},
            "silver": elixir["silver"],
            "skill_soul": elixir["skill_soul"],
            "action": {
                "item_operation": {
                    "kind": "equip_elixir",
                    "item_id": elixir["item_id"],
                    "source_id": elixir["item_id"],
                    "count": 1,
                }
            },
        },
    ]


def place_followups(base, additions, replacements):
    """Order added dependencies before their former bypass rows.

    Args:
        base: Original rows with their implicit order intact.
        additions: All new ordinary mission rules.
        replacements: Former bypass rows with updated prerequisites.

    Returns:
        Ordered quest rules whose unrelated implicit predecessors are preserved.
    """
    rules = []
    previous = None
    for row in base:
        key = row["mission_id"]
        actual = replacements.get(key, row)
        rules.append(
            actual
            if actual.keys() & {"prerequisite_id", "prerequisite_any_of"}
            else dict(actual, prerequisite_id=previous)
        )
        previous = key
    rules.extend(additions)
    present = {row["mission_id"] for row in rules}
    result, known = [], {None}
    while rules:
        pending = []
        for row in rules:
            dependencies = row.get("prerequisite_any_of", ()) or (row.get("prerequisite_id"),)
            if set(dependencies) & present <= known:
                result.append(row)
                known.add(row["mission_id"])
            else:
                pending.append(row)
        if len(pending) == len(rules):
            raise ValueError(f"Unresolved quest prerequisites: {[row['mission_id'] for row in pending]}")
        rules = pending
    return result


def assemble(configs, pack, apk, schema, output, bag_output):
    """Install verified supply rules and write a new world and backpack profile pair.

    Args:
        configs: Owned world profile first, followed by its support layers.
        pack: Local supply, contact and reward data.
        apk: Matching Global client package.
        schema: Matching numeric field declarations.
        output: New world profile path.
        bag_output: New inventory catalog path.

    Returns:
        Counts and mission IDs for the assembled rules.

    Raises:
        ValueError: Rules, sources or destination profile paths are inconsistent.
    """
    if len({output, bag_output, *configs}) != len(configs) + 2 or any(path.exists() for path in (output, bag_output)):
        raise ValueError("Choose distinct unused world and bag paths")
    settings, start, options = load_profile(configs)
    root = Path(settings["game_profession_cdn_root"])
    if any(path.is_relative_to(root) for path in (output, bag_output)):
        raise ValueError("Write profiles outside the mounted resource tree")
    check_native(root, pack, apk, schema)
    document = relocate_document(configs[0], output.parent, arguments=settings)
    profiles = document["scenario"]["profiles"]
    scenes = {scene.class_id: scene for scene in (start, *options["extra_scenes"])}
    supplier = pack["supplier"]
    shop = options.get("shop")
    if shop is None or shop["scene_class"] != supplier["scene_class"] or shop["npc_data_id"] != supplier["npc"]:
        raise ValueError("The cooking supply requires the existing public shop")
    required = {pack[name]["contact"]["scene_class"] for name in (*PUBLIC_RULES, *TRAINING)} | {supplier["scene_class"]}
    if not required <= public_destinations(scenes, start.class_id) or any(
        start.class_id not in public_destinations(scenes, scene_id) for scene_id in required
    ):
        raise ValueError("Use public supply scenes with return paths")
    contacts, actors = check_contacts(root, pack, scenes)
    shoal, recipe = (pack[key] for key in ("shoal", "recipe"))
    craft = profiles["craft"]
    craft["additional_recipes"] = [*craft.get("additional_recipes", ()), recipe]
    document.setdefault("economy", {})
    economy = document["economy"]
    economy.setdefault("shop", {})
    sales = economy["shop"]
    slot = str(supplier["slot"])
    if slot in sales:
        raise ValueError(f"The requested fish supply slot {slot} is already occupied")
    sales[slot] = supplier["offer"]
    layouts, places = workshops(root, pack, scenes)
    for layout in layouts:
        profiles["extra_scene"].append(tomlkit.item(layout))
    before = parse_missions(options["quest"])
    base = read_quest_profile(settings["game_quest"])
    professions = sorted({profession for profession, _ in options["creation_models"]})
    regular = attach_rows(base, pack, contacts, places, professions)[len(base) :]
    by_id = {row["mission_id"]: row for row in base}
    garden = pack["gardener"]
    gardens, replacements = garden_rows(base, before, garden, scenes[garden["scene_class"]], root, actors)
    for row in regular:
        key = row["mission_id"]
        if key in WORKSHOP_FOLLOWUPS:
            successor, old = WORKSHOP_FOLLOWUPS[key]
            original = by_id[successor]
            if original.get("prerequisite_id") != old or original["action"] != {"speak": True}:
                raise ValueError(f"Workshop {key} has a different installed successor")
            replacements[successor] = dict(original, prerequisite_id=key, legacy_admission={"prerequisite_id": old})
            row["excluded_missions"] = [successor]
    episodes, episode_items = mount_episodes(root, pack, scenes, professions, profiles, actors, sales)
    clues, clue_items = mount_clues(root, pack["clues"], scenes, profiles, actors)
    media, media_items = attach_media(root, pack["media"], scenes, profiles, actors)
    append_scene_actors(document, actors)
    new = [*regular, *gardens, *training_rows(pack, contacts, before), *episodes, *clues, *media]
    profiles["quest"] = toml_values(place_followups(base, new, replacements))
    added_ids = {row["mission_id"] for row in new}
    profiles["bag"] = reference(bag_output, output.parent)
    bag = tomlkit.parse(Path(settings["game_bag"]).read_text(encoding="utf-8-sig"))
    plus = {pack["purchase"]["item_id"]: True, shoal["item_id"]: False, recipe["item_id"]: False}
    note = pack["note"]
    plus.update(dict.fromkeys((*note["pages"], note["item_id"], note["reward"], garden["fertilizer"]), True))
    for name in WORKSHOPS:
        recipe = pack[name]["recipe"]
        plus.update(dict.fromkeys((recipe["material"], recipe["product"]), True))
    forge, elixir = (pack[key] for key in TRAINING)
    plus.update(
        dict.fromkeys((forge["product"], elixir["item_id"], *(item["item_id"] for item in forge["materials"])), True)
    )
    plus.update(dict.fromkeys((*episode_items, *clue_items, *media_items), True))
    for key, bound in plus.items():
        bag["items"].setdefault(str(key), {"bound": bound})
    document.add(tomlkit.comment("Includes the authored G3 supply quests. See quest-supplies.toml."))
    with ExitStack() as cleanup:
        with bag_output.open("x", encoding="utf-8") as stream:
            cleanup.callback(bag_output.unlink)
            stream.write(tomlkit.dumps(bag))
        staging = cleanup.enter_context(staged_toml(output, document))
        _, primary, combined = load_profile([staging, *configs[1:]])
        after = parse_missions(combined["quest"])
        if after.keys() - before.keys() != added_ids or any(
            after.get(key) != row for key, row in before.items() if key not in replacements
        ):
            raise ValueError("The assembled supplies changed unrelated mission rules")
        added = {key: after[key] for key in added_ids | replacements.keys()}
        inventory = parse_bag(combined["bag"])
        cooking = parse_craft(combined["craft"], inventory)
        settings_model = ConfigFiles.load([staging, *configs[1:]]).model
        shop = parse_shop(combined["shop"], inventory, offers=settings_model.economy.shop)
        offer = shop.catalogs[shop.shop_id][supplier["slot"]]
        if (offer.item_id, offer.buy_price, offer.quantity) != tuple(
            supplier["offer"][key] for key in ("id", "price", "quantity")
        ):
            raise ValueError("The live shop omitted the mounted fish offer")
        locales = {scene.class_id: scene for scene in (primary, *combined["extra_scenes"])}
        validate_item_operation_sources(added, locales, cooking, None, {}, bag=inventory)
        validate_mission_rewards(added, inventory)
        scripted, returns = {}, {}
        for quest in added.values():
            validate_pickup_scene(quest, locales)
            register_copy_route(quest, locales, scripted, returns)
        if os.name == "nt":
            staging.rename(output)
        else:
            output.hardlink_to(staging)
        cleanup.pop_all()
        staging.unlink(missing_ok=True)
    return {"base": len(before), "loaded": len(after), "added": sorted(added_ids), "rewired": sorted(replacements)}


@cache_catalog_reads()
def main(argv=None):
    """Read the selected mounted profile and publish a new local supply profile.

    Args:
        argv: Optional explicit command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Reviewed supply policy")
    for option in ("apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            assemble(
                [path.resolve() for path in args.config],
                read_profile_document(args.pack),
                args.apk,
                args.schema,
                args.output.resolve(),
                args.bag_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
