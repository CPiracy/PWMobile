"""Compose checked local route objectives and their terrain into a new profile."""

import argparse
import json
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from attach_quest_attuned import add_scene_profiles
from attach_quest_defeats import COMBAT_OWNER, staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_movement_routes import SCENE_FIELDS, rebase_owner_paths
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import limit_fields, load_tables
from build_global_quest_reward_profile import fixed_rewards
from compile_quest_balance import BalancePlan
from prepare_quest_level_nine import order_quests

from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_destinations import mounted_ground
from pwm.config.quests import ChoiceBranches
from pwm.game.global_combat import parse_combat
from pwm.game.global_missions import (
    MissionArea,
    parse_missions,
    register_copy_route,
    validate_area_scene,
    validate_arrival_defeat,
    validate_arrival_scene,
    validate_arrival_walk,
    validate_pickup_scene,
)
from pwm.game.movement_routes import movement_routes
from pwm.game.trail_trials import check_trail_scene


def route_awards(bonus_id, bonus, fixed_only):
    """Import fixed native channels, optionally excluding conditional choices."""
    if fixed_only:
        bonus = bonus | {
            "m_ChoosedID": 0,
            "m_GoldIssueRandomId": 0,
            "m_ProItemID": [],
            "m_ProNum": [],
        }
    rewards = fixed_rewards(bonus_id, bonus)
    if bonus.get("m_TitleID", 0) > 0:
        rewards["title_id"] = bonus["m_TitleID"]
    return {
        key: value
        for key, value in rewards.items()
        if isinstance(value, list) and value or type(value) is int and value > 0
    }


REWARD_FIELDS = {
    "experience",
    "silver",
    "skill_soul",
    "items",
    "profession_items",
    "title_id",
}


def authored_missions(rows, references, links, tables, limits=None):
    """Bind each authored action to its release, exact prerequisites and awards."""
    result = []
    payouts = {}
    if any("local_payout" in row for row in rows):
        policy = Path(__file__).resolve().parents[1] / "prototype/config/acceptance/quest-balance.toml"
        plan = BalancePlan.model_validate(read_profile_document(policy))
        payouts = {key: (goal.pay, plan.payouts[goal.pay]) for goal in plan.goals for key in goal.ids}
    for row in rows:
        key = row["mission_id"]
        reference = references[key]
        is_client, _, (_, objective) = links[key]
        limit_id, reward_id = int(reference["LimitID"]), int(reference["BonusID"])
        limit = (
            limits[limit_id]
            if limits is not None
            else limit_fields(tables["MisLimit"][limit_id])
        )
        native_logic = row.get("native_logic")
        client_choice = row.get("client_choice", False)
        client_bridge = row.get("client_bridge", False)
        if (
            is_client != (client_choice or client_bridge)
            or client_bridge
            and (client_choice or native_logic not in (14, 18, 21, 25, 27))
            or native_logic is not None
            and objective != native_logic
            or client_choice
            and (
                objective != 20
                or set(
                    ChoiceBranches.model_validate(
                        row["action"]["choose_branch"]
                    ).successors
                )
                != set(links[key][1].values())
            )
        ):
            raise ValueError(f"Mission {key} has incompatible native logic")
        mission = {
            key: value
            for key, value in row.items()
            if key
            not in {
                "native_logic",
                "fixed_only",
                "native_limit",
                "native_copy",
                "native_copy_table",
                "native_pickup",
                "native_quiz",
                "native_action_site",
                "native_transition",
                "native_defeat_count",
                "native_defeat_model",
                "client_choice",
                "client_bridge",
                "verify_client_area",
                "profession_awards",
                "empty_tool_slot",
                "experience_override",
                "local_payout",
            }
        }
        parent = row.get("prerequisite_id")
        if parent == {"json_null": True}:
            parent = None
        predecessors = row.get(
            "prerequisite_any_of", [] if parent is None else [parent]
        )
        access = row.get("access") or row["action"].get("copy_scene", {})
        level = access.get("min_level", 1)
        expected = ({"PreMisIDOr": predecessors} if predecessors else {}) | (
            {"LowLevel": level} if level > 1 else {}
        )
        if excluded := row.get("excluded_missions"):
            expected["PreMisIDNot"] = excluded
        expected.update(row.get("native_limit", {}))
        if native_copy := row.get("native_copy"):
            copy_table = row.get("native_copy_table", "MisCopyScene")
            if copy_table != (
                "MisMultiCopyScene" if objective == 15 else "MisCopyScene"
            ):
                raise ValueError(f"Mission {key} has an incompatible native copy table")
            copy = tables[copy_table][int(reference["LogicID0"])]
            if [
                copy["m_EnterSceneID"],
                copy["m_EnterNpcDataID"],
                copy["m_SceneID"],
            ] != native_copy:
                raise ValueError(
                    f"Mission {key} has an incompatible native copy binding"
                )
        if limit != expected or REWARD_FIELDS & mission.keys():
            raise ValueError(
                f"Mission {key} differs from its reviewed native admission or awards: {limit}"
            )
        bonus = tables["MisBonus"][reward_id]
        if row.get("empty_tool_slot"):
            if (bonus["m_ToolID"], bonus["m_ToolNum"]) != ([-1, -1], [1, 0]):
                raise ValueError(f"Mission {key} has a different empty tool slot")
            bonus = bonus | {"m_ToolNum": [0, 0]}
        profession_items = {}
        if row.get("profession_awards"):
            pairs = zip(bonus["m_ProItemID"], bonus["m_ProNum"], strict=True)
            for profession, (item, quantity) in enumerate(pairs):
                if item > 0 and quantity == 1:
                    profession_items[str(profession)] = item
                elif item > 0 or quantity > 0:
                    raise ValueError(
                        f"Mission {key} has an unsupported profession reward"
                    )
            if not profession_items:
                raise ValueError(f"Mission {key} has no profession item to import")
            bonus = bonus | {"m_ProItemID": [], "m_ProNum": []}
        reward = route_awards(reward_id, bonus, row.get("fixed_only", False))
        if profession_items:
            reward["profession_items"] = profession_items
        if "experience_override" in row:
            value = row["experience_override"]
            if type(value) is not int or not 0 <= value <= reward.get("experience", 0):
                raise ValueError(f"Mission {key} has an invalid experience adjustment")
            reward["experience"] = value
        if "local_payout" in row:
            if (
                reward or row.get("fixed_only") or "experience_override" in row
                or key not in payouts or row["local_payout"] != payouts[key][0]
            ):
                raise ValueError(f"Mission {key} cannot use this local payout")
            reward = payouts[key][1].model_dump(exclude_none=True)
        result.append(mission | reward)
    return result


def verify_client_actions(root, rows, links, references, tables):
    """Match client survey receipts to native objectives, duration and graph."""
    bridges = {
        row["area_prerequisite"]["area_mission_id"]: row
        for row in rows
        if row.get("verify_client_area")
    }
    source_actions = {key: int(references[key]["LogicID0"]) for key in bridges}
    actions = (
        localized_rows(
            root,
            "MisAction",
            set(source_actions.values()),
            (
                "TarSceneID",
                "TarPosX",
                "TarPosY",
                "TarPosZ",
                "TarPosRadius",
                "ActionTime",
                "ActionIdPlayer",
            ),
        )
        if bridges
        else {}
    )
    for key, row in bridges.items():
        client, next_ids, (_, kind) = links[key]
        source = actions[source_actions[key]]
        declared = row["verify_client_area"]
        (area,) = row["area_prerequisite"]["areas"]
        native_limits = limit_fields(
            tables["MisLimit"][int(references[key]["LimitID"])]
        )
        if (
            client is not True
            or kind != 14
            or row["mission_id"] not in next_ids.values()
            or row["prerequisite_id"] not in native_limits.get("PreMisIDOr", ())
            or area["seconds"] != float(source["ActionTime"])
            or area["radius"] > float(source["TarPosRadius"])
            or int(source["ActionIdPlayer"]) <= 0
            or declared
            != [
                int(source["TarSceneID"]),
                *(float(source[f"TarPos{axis}"]) for axis in "XYZ"),
            ]
        ):
            raise ValueError(f"Client action {key} has incompatible area evidence")


def verify_client_bridges(root, rows, links, references, tables):
    """Match explicit local proofs to the native client mechanism and target map."""
    timed = {
        row["mission_id"]: int(references[row["mission_id"]]["LogicID0"])
        for row in rows
        if row.get("client_bridge") and row["native_logic"] == 14
    }
    actions = (
        localized_rows(
            root,
            "MisAction",
            set(timed.values()),
            (
                "TarSceneID",
                "ActionTime",
                "TarPosX",
                "TarPosY",
                "TarPosZ",
                "TarPosRadius",
            ),
        )
        if timed
        else {}
    )
    for row in rows:
        if not row.get("client_bridge"):
            continue
        key = row["mission_id"]
        _, _, (_, kind) = links[key]
        action = row["action"]
        if kind == 14:
            native = actions[timed[key]]
            valid = action.get("interaction_seconds") == float(
                native["ActionTime"]
            ) and row["scene_class"] == int(native["TarSceneID"])
            if row.get("native_action_site"):
                source = tuple(float(native[f"TarPos{axis}"]) for axis in "XYZ")
                point = action["position"]
                valid = (
                    valid
                    and tuple(point[::2]) == source[::2]
                    and abs(point[1] - source[1]) <= 0.75
                    and action["radius"] <= float(native["TarPosRadius"])
                )
        elif kind == 18:
            photo = tables["MisTakePhoto"][int(references[key]["LogicID0"])]
            valid = (
                photo["m_NeedSceneClassId"] == row["scene_class"]
                and action.get("requires_interaction") is True
                and action.keys() == {"position", "radius", "requires_interaction"}
            )
        elif kind == 21:
            answer = action.get("quiz_answer")
            native = (
                tables["MisQA"][row["native_quiz"]] if "native_quiz" in row else None
            )
            valid = type(answer) is int and (
                native is None
                or native["m_MissionID"] == key
                and native["m_CorrectAnswer"] == answer
            )
        elif kind == 25:
            valid = action.get("world_chat") is True
        else:
            valid = (
                kind == 27
                and action.get("movement_checkpoint", {}).get("mode") == "jump"
            )
        if not valid:
            raise ValueError(f"Client mission {key} lacks a checked native bridge")


def verify_defeats(root, rows, actors, references, tables):
    """Check each released kill quota and model against the actual mission action.

    Args:
        root: Mounted resource directory.
        rows: Author declarations before installation.
        actors: Actors for staged private battles.
        references: Release base records indexed by mission.
        tables: Decoded native logic tables.

    Raises:
        ValueError: A quota, live target model or source row disagrees.
    """
    defeats = {row["mission_id"]: row for row in rows if "native_defeat_count" in row}
    if not defeats:
        return
    counts = progress_counts(root, defeats.keys())
    for key, row in defeats.items():
        expected = row["native_defeat_count"]
        action = row["action"]
        targets = action.get("copy_scene", {}).get("defeat_targets", [])
        loot = action.get("loot", {})
        actual = len(targets) if targets else loot.get("count")
        if counts.get(key) != [expected] or actual != expected:
            raise ValueError(f"Mission {key} has a different native defeat count")
        if model := row.get("native_defeat_model"):
            native = tables["MisKillMonster"][int(references[key]["LogicID0"])]
            roster = (
                {actor["data_id"] for actor in actors if actor["server_id"] in targets}
                if targets else {loot.get("npc_data_id"), *loot.get("additional_npc_data_ids", [])}
            )
            if native["m_MonsterDataID"] != model or roster != {model}:
                raise ValueError(f"Mission {key} has a different native enemy")


def verify_native_transitions(rows, references, tables):
    """Match the reviewed scripted return to its actual mission event binding."""
    for row in rows:
        if "native_transition" not in row:
            continue
        key = row["mission_id"]
        trigger_id, behavior_id, destination = row["native_transition"]
        trigger = tables["MisEventTrigger"][trigger_id]
        behavior = tables["MisBehavior"][behavior_id]
        if (
            int(references[key]["EventTriggerID"]) != trigger_id
            or (2, behavior_id)
            not in zip(trigger["m_EventType"], trigger["m_BehaviorID"], strict=True)
            or behavior["m_Type"] != 100
            or behavior["m_Param"][0] != destination
            or row["enter_scene_on_turn_in"] != destination
        ):
            raise ValueError(f"Mission {key} has a different native scene transition")


def verify_native_actors(root, actors):
    """Bind the copy roster to selected release NPC rows, including disabled rows."""
    reviewed = [row for row in actors if "native_actor_row" in row]
    if not reviewed:
        return
    sources = {}
    for disabled in (False, True):
        selected = {
            row["native_actor_row"]
            for row in reviewed
            if row.get("allow_disabled_actor", False) == disabled
        }
        if selected:
            sources.update(
                localized_rows(
                    root,
                    "ClientNpc",
                    selected,
                    ("DataID", "SceneID"),
                    allow_disabled=disabled,
                )
            )
    for row in reviewed:
        source = sources[row["native_actor_row"]]
        if (
            int(source["DataID"]) != row["data_id"]
            or int(source["SceneID"]) != row["native_actor_scene"]
        ):
            raise ValueError(
                f"Actor {row['server_id']} has a different native model or scene"
            )


def verify_native_pickups(root, rows, references, links, tables):
    """Bind the physical collection receipt to the native client step and local map."""
    candidates = {row["native_pickup"]: row for row in rows if "native_pickup" in row}
    if not candidates:
        return
    counts = progress_counts(root, candidates.keys())
    for key, row in candidates.items():
        pickup = row["pickup_prerequisite"]
        client, next_steps, (_, logic) = links[key]
        source = references[key]
        native = tables["MisPickItem"][int(source["LogicID0"])]
        limit = limit_fields(tables["MisLimit"][int(source["LimitID"])])
        if (
            not client
            or logic != 9
            or pickup["pickup_mission_id"] != key
            or pickup["scene_class"] != native["m_TarSceneID"]
            or native["m_TarIndex"] != len(pickup["targets"])
            or row["mission_id"] not in next_steps.values()
            or limit.get("PreMisIDOr") != [row["prerequisite_id"]]
            or counts.get(key) != [sum(target["count"] for target in pickup["targets"])]
        ):
            raise ValueError(f"Client pickup {key} has a different native route")


def copy_profile(root, row):
    """Prepare a fresh numbered scene using its mounted POLE and authorized exit."""
    key = row["class_id"]
    allow_disabled = row.get("allow_disabled_scene", False)
    if type(allow_disabled) is not bool:
        raise ValueError("A disabled native copy override must be boolean")
    native = localized_rows(
        root,
        "SceneClass",
        {key},
        (*SCENE_FIELDS, "Near_SceneID"),
        allow_disabled=allow_disabled,
    )[key]
    source = int(native["SourceSceneClass"])
    if source <= 0:
        source = int(native["Near_SceneID"])
    if (
        native["Type"] != "2"
        or int(native["CopySceneID"]) <= 0
        or source != row["native_source"]
    ):
        raise ValueError(f"Route scene {key} has an incompatible native map")
    path, ground = mounted_ground(root, native, key)
    position = row.get("spawn") or [float(native[f"Entry_{axis}"]) for axis in "xyz"]
    try:
        if row.get("exact_spawn"):
            spawn = tuple(position)
            if not ground.on_surface(spawn):
                raise ValueError("Selected spawn is not on a dry surface")
        else:
            spawn = (
                tuple(position)
                if row.get("allow_pole_swim") and ground.in_water(position)
                else ground.resolve_entry(position)
            )
    except ValueError as error:
        raise ValueError(
            f"Route scene {key} has an invalid entry hint: {position}"
        ) from error
    layout = {key: value for key, value in row.items() if key not in {"native_source", "exact_spawn", "allow_disabled_scene"}}
    layout.update(spawn=list(spawn), ground_poles=str(path), require_ground_contact=True)
    if not row.get("exact_spawn"):
        layout.setdefault("safe_point_fallback", list(spawn))
    return layout


def prepare_scenes(root, profiles, scenes, pack):
    """Mount new routes and keep their checked landings available if SceneClass Safe fails.

    Args:
        root: Mounted release data.
        profiles: World profiles to update.
        scenes: Current scenes keyed by class ID.
        pack: Route, scene and actor declarations.

    Raises:
        ValueError: A map is incompatible or a change conflicts with the installed world.
    """
    layout_index = {
        row["class_id"]: row
        for row in (profiles["scene"], *profiles["extra_scene"])
        if isinstance(row, dict)
    }
    for row in pack.get("public_maps", ()):
        key = row["class_id"]
        if key in scenes or key in layout_index or row.keys() != {"class_id", "spawn"}:
            raise ValueError(f"Unexpected new public map {key}")
        native = localized_rows(
            root, "SceneClass", {key}, ("Type", "CopySceneID", "ScenePolesInfo")
        )[key]
        if native["Type"] not in ("0", "1") or native["CopySceneID"] != "0":
            raise ValueError(f"Scene {key} is not a native public map")
        path, ground = mounted_ground(root, native, key)
        landing = ground.resolve_entry(row["spawn"])
        layout = row | {
            "spawn": list(landing),
            "safe_point_fallback": list(landing),
            "ground_poles": str(path),
            "require_ground_contact": True,
        }
        profiles["extra_scene"].append(layout)
        layout_index[key] = profiles["extra_scene"][-1]
    altered = {row["scene_class"] for row in pack.get("actors", [])} | {
        row["class_id"] for row in pack.get("scene_changes", [])
    }
    discovered = (altered & scenes.keys()) - layout_index.keys()
    if discovered:
        add_scene_profiles(
            profiles, scenes, root, dict.fromkeys(sorted(discovered), ())
        )
        layout_index.update(
            (row["class_id"], row)
            for row in profiles["extra_scene"]
            if isinstance(row, dict)
        )
    selected = set()
    for row in pack.get("copies", []):
        key = row["class_id"]
        if key in scenes or key in selected:
            raise ValueError(f"Route scene {key} is already installed")
        layout = copy_profile(root, row)
        profiles["extra_scene"].append(layout)
        layout_index[key] = profiles["extra_scene"][-1]
        selected.add(key)
    for row in pack.get("scene_changes", []):
        key = row["class_id"]
        profile = layout_index[key]
        if row.keys() - {
            "class_id",
            "practice_jump",
            "allow_pole_swim",
            "player_data_ids",
            "practice_flight",
            "feitian_routes",
            "heavenfall_bosses",
        }:
            raise ValueError(f"Route scene {key} has an unsupported scene change")
        if "feitian_routes" in row:
            profile["feitian_routes"] = [
                *profile.get("feitian_routes", ()),
                *row["feitian_routes"],
            ]
        for field in row.keys() - {"class_id", "feitian_routes"}:
            if field in profile:
                raise ValueError(f"Route scene {key} already defines {field}")
            profile[field] = row[field]
    for row in pack.get("actors", []):
        key = row["scene_class"]
        layout_index[key].setdefault("npcs", []).append(
            {
                field: value
                for field, value in row.items()
                if field
                not in {
                    "scene_class",
                    "native_actor_row",
                    "native_actor_scene",
                    "allow_disabled_actor",
                }
            }
        )


def verify_geometry(routes, missions, added, options, scenes):
    """Validate the new contacts, movement approaches and private destinations."""
    movement_routes(missions, scenes, scene_players=options.get("scene_players", False))
    scripted, returns = {}, {}
    for key in added:
        quest = missions[key]
        for contact in (quest.npc, quest.turn_in_npc):
            if contact is not None and contact.area is not None:
                if contact == quest.turn_in_npc and quest.report_at_temporary_contact is not None:
                    continue
                scene = scenes[contact.scene_class]
                if not any(
                    npc.data_id == contact.data_id
                    and npc.force in (0, 1)
                    and scene.reaches_objective(npc.position, contact.area)
                    for npc in scene.npcs
                ):
                    raise ValueError(
                        f"Mission {key} lacks its local contact in scene {scene.class_id}"
                    )
        if quest.area_prerequisite is not None:
            validate_area_scene(quest, scenes)
        if quest.pickup_steps:
            validate_pickup_scene(quest, scenes)
        if quest.trail is not None:
            check_trail_scene(quest, scenes[quest.trail_scene])
        if quest.arrival_scene is not None:
            validate_arrival_scene(quest, scenes)
        if quest.turn_in_on_move or quest.arrival_report:
            validate_arrival_walk(quest, scenes)
        if quest.turn_in_on_defeat:
            validate_arrival_defeat(quest, scenes)
        if quest.copy_scene is not None:
            register_copy_route(quest, scenes, scripted, returns)
            destination = scenes[quest.copy_scene.scene_class]
            position = destination.spawn
            for event in quest.copy_scene.events:
                if event.interaction is not None:
                    steps = route_to(destination, position, event.interaction, dry_only=not destination.allow_pole_swim)
                    if steps:
                        position = steps[-1]
    for route in routes:
        scene = scenes[route["class_id"]]
        for area in route["areas"]:
            route_to(
                scene, scene.spawn, MissionArea(tuple(area[:3]), area[3]), dry_only=True
            )
    parse_combat(options.get("combat"), scenes, missions)


def stage_companions(stack, configs, outputs, profiles, targets, bag_items):
    """Stage selected bag items and combat target rules beside their final outputs."""
    owner = configs[0]
    mapping, staged = {}, []
    if bag_items:
        if outputs["bag"] is None:
            raise ValueError("Provide --bag-output for the selected route rewards")
        bag = tomlkit.parse(
            (owner.parent / profiles["bag"]).read_text(encoding="utf-8-sig")
        )
        for item in sorted(bag_items):
            bag["items"].setdefault(str(item), {"bound": True})
        staged.append(
            (stack.enter_context(staged_toml(outputs["bag"], bag)), outputs["bag"])
        )
        profiles["bag"] = str(staged[-1][0])
    if targets:
        if outputs["combat"] is None:
            raise ValueError("Provide --combat-output for the selected opponents")
        combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
        combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
        rebase_owner_paths(combat, combat_owner.parent)
        combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
        combat_stage = stack.enter_context(staged_toml(outputs["combat"], combat))
        mapping[combat_owner] = combat_stage
        staged.append((combat_stage, outputs["combat"]))
    return mapping, staged



def stage_abyssal_roster(root, pack):
    """Expand a checked list of Abyssal floors into role-owned combat actors."""
    source = pack.get("abyssal_roster")
    if source is None:
        return
    room, = (row for row in pack["copies"] if row["class_id"] == source["scene_class"])
    pattern = source["pattern"]
    events = {entry["event_id"] for entry in pattern}
    rows = localized_rows(root, "ForeignLandEvent", events, ("SceneClassId", "EvtType"))
    if (
        events != rows.keys()
        or any(int(row["SceneClassId"]) != room["class_id"] or row["EvtType"] != "2" for row in rows.values())
        or pattern[0]["event_id"] != room["abyssal_event_id"]
        or not 1 <= source["gated_floor"] <= source["floor_count"]
    ):
        raise ValueError("Abyssal layers require verified combat events and a valid milestone gate")
    actors = pack.setdefault("actors", [])
    targets = pack.setdefault("combat_targets", [])
    track = room["abyssal_stages"] = []
    room["abyssal_gate"] = [source["gated_floor"], source["gated_mission"]]
    preceding = []
    for layer in range(1, source["floor_count"] + 1):
        template = pattern[(layer - 1) % len(pattern)]
        target_id = source["target_base"] + layer
        track.append([target_id, template["event_id"]])
        actors.append(
            {
                "scene_class": room["class_id"],
                "server_id": target_id,
                "data_id": template["data_id"],
                "position": template["position"],
                "level": template["initial_level"] + layer - 1,
                "force": 3,
            }
        )
        target = {
            "scene_class": room["class_id"],
            "server_id": target_id,
            "hp": template["hp"],
            "experience": 0,
            "requires_defeated": preceding,
        }
        targets.append(target)
        preceding = [target_id]


def stage_battle_batches(root, pack):
    """Expand authored waves into individually tracked native enemies."""
    batches = pack.get("battle_batches", ())
    if not batches:
        return
    models = {batch["npc_data_id"] for batch in batches}
    attributes = localized_rows(root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId"), integers=True)
    missions = {row["mission_id"]: row for row in pack["missions"]}
    for batch in batches:
        model = batch["npc_data_id"]
        native = {key: int(value) for key, value in attributes[model].items()}
        if native["CombatNPC"] != 1 or native["ForceId"] not in (2, 3):
            raise ValueError(f"Battle wave model {model} is not a native enemy")
        for mission_id in batch["missions"]:
            row = missions[mission_id]
            copy = row["action"]["copy_scene"]
            if "defeat_targets" in copy:
                raise ValueError(f"Battle wave {mission_id} already has a roster")
            roster = []
            preceding = []
            for index in range(batch["rounds"]):
                wave = []
                for slot, location in enumerate(batch["positions"]):
                    actor = batch["actor_base"] + mission_id * 100 + index * len(batch["positions"]) + slot
                    pack.setdefault("actors", []).append({
                        "scene_class": copy["scene_class"],
                        "server_id": actor,
                        "data_id": model,
                        "position": location,
                        "level": native["Level"],
                        "force": native["ForceId"],
                    })
                    pack.setdefault("combat_targets", []).append({
                        "scene_class": copy["scene_class"],
                        "server_id": actor,
                        "hp": batch["hp"],
                        "experience": 0,
                        "requires_mission": mission_id,
                        "requires_defeated": preceding,
                    })
                    wave.append(actor)
                preceding = wave
                roster.extend(wave)
            if not roster or len(roster) > 100 or row.get("native_defeat_model", model) != model:
                raise ValueError(f"Invalid staged battle wave {mission_id}")
            copy["defeat_targets"] = roster
            if row.get("native_defeat_count"):
                copy["target_groups"] = [roster]


def replace_legacy_routes(profiles, previous, rows, declarations):
    """Move explicitly matched legacy records into the route while keeping their awards."""
    mounted = {row["mission_id"]: row for row in profiles["quest"]}
    changes = {row["mission_id"]: row for row in rows}
    keys = set()
    for entry in declarations:
        key = entry["mission_id"]
        old = previous.get(key)
        if (
            entry.keys() != {"mission_id", "scene_class", "prerequisites"}
            or old is None
            or key not in mounted
            or key not in changes
            or key in keys
            or old.scene_class != entry["scene_class"]
            or old.prerequisites != tuple(entry["prerequisites"])
        ):
            raise ValueError(f"Mission {key} does not match the reviewed older route")
        keys.add(key)
        replacement = changes[key]
        for field in REWARD_FIELDS:
            replacement.pop(field, None)
            if field in mounted[key]:
                replacement[field] = mounted[key][field]
    for key, row in mounted.items():
        if (
            key not in keys
            and "prerequisite_id" not in row
            and "prerequisite_any_of" not in row
        ):
            predecessor = previous[key].prerequisite_id
            row["prerequisite_id"] = (
                predecessor if predecessor is not None else {"json_null": True}
            )
    profiles["quest"] = order_quests(
        [
            *(changes.get(key, row) for key, row in mounted.items()),
            *(row for key, row in changes.items() if key not in mounted),
        ]
    )
    return keys


@cache_catalog_reads()
def attach(configs, pack, apk, schema, outputs):
    """Install verified route actions without altering previous effective quests."""
    if pack.keys() - {
        "missions",
        "copies",
        "public_maps",
        "scene_changes",
        "actors",
        "combat_targets",
        "approaches",
        "successors",
        "flight_passages",
        "choice_attachments",
        "abyssal_roster",
        "battle_batches",
        "replacements",
    }:
        raise ValueError("Unsupported authored route section")
    owner, output = configs[0], outputs["world"]
    filenames = [path for path in outputs.values() if path is not None]
    if len(set(filenames)) != len(filenames) or any(
        path.exists() for path in filenames
    ):
        raise FileExistsError("All route outputs must be distinct unused paths")
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    table_names = ["MisLimit", "MisBonus", "MisCopyScene"]
    if any(
        row.get("native_copy_table") == "MisMultiCopyScene" for row in pack["missions"]
    ):
        table_names.append("MisMultiCopyScene")
    if any(
        row.get("client_bridge") and row["native_logic"] == 18
        for row in pack["missions"]
    ):
        table_names.append("MisTakePhoto")
    if any("native_defeat_model" in row for row in pack["missions"]):
        table_names.append("MisKillMonster")
    if any("native_quiz" in row for row in pack["missions"]):
        table_names.append("MisQA")
    if any("native_transition" in row for row in pack["missions"]):
        table_names.extend(("MisEventTrigger", "MisBehavior"))
    if any(row.get("native_pickup") for row in pack["missions"]):
        table_names.append("MisPickItem")
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            table_names,
        ).items()
    }
    stage_battle_batches(root, pack)
    references, links = read_mission_server_rows(root), read_mission_links(root)
    verify_client_actions(root, pack["missions"], links, references, tables)
    verify_client_bridges(root, pack["missions"], links, references, tables)
    verify_native_pickups(root, pack["missions"], references, links, tables)
    verify_defeats(root, pack["missions"], pack.get("actors", []), references, tables)
    verify_native_transitions(pack["missions"], references, tables)
    verify_native_actors(root, pack.get("actors", ()))
    rows = authored_missions(pack["missions"], references, links, tables)
    previous = parse_missions(options["quest"])
    added = {row["mission_id"] for row in rows}
    declared = pack.get("replacements", [])
    if (
        not added
        or len(added) != len(rows)
        or added.intersection(previous) != {row["mission_id"] for row in declared}
    ):
        raise ValueError(
            "Authored route IDs must be distinct and any legacy replacements declared. "
            f"Found existing IDs {sorted(added.intersection(previous))}, "
            f"declared {sorted(row['mission_id'] for row in declared)}"
        )
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    rebase_owner_paths(document, owner.parent)
    profiles = document["scenario"]["profiles"]
    installed = {row["mission_id"]: row for row in profiles["quest"]}
    successors = {}
    for entry in pack.get("successors", []):
        key, successor = entry["mission_id"], entry["auto_accept_next"]
        if (
            key not in installed
            or "auto_accept_next" in installed[key]
            or successor not in added
            or key in successors
        ):
            raise ValueError(f"Unexpected installed successor for mission {key}")
        installed[key]["auto_accept_next"] = successors[key] = successor
    choices = {}
    for entry in pack.get("choice_attachments", []):
        key, choice = entry["mission_id"], entry["choice_prerequisite"]
        original = installed.get(key)
        if (
            original is None
            or "choice_prerequisite" in original
            or key in choices
            or choice not in added
        ):
            raise ValueError(f"Unexpected installed choice for mission {key}")
        original["choice_prerequisite"] = choices[key] = choice
        original["choice_alternative"] = True
    upgraded = set()
    for entry in pack.get("flight_passages", []):
        key, copy = entry["mission_id"], entry["copy_scene"]
        original = installed.get(key)
        if (
            original is None
            or original["action"] != {"arrival_scene": copy}
            or key in upgraded
        ):
            raise ValueError(
                f"Flight upgrade requires the original arrival record for mission {key}"
            )
        original["action"]["movement_checkpoint"] = {
            "mode": "fly",
            "position": entry["position"],
            "radius": entry["radius"],
        }
        upgraded.add(key)
    if declared:
        replaced = replace_legacy_routes(profiles, previous, rows, declared)
    else:
        profiles["quest"].extend(rows)
        replaced = set()
    stage_abyssal_roster(root, pack)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    prepare_scenes(root, profiles, scenes, pack)
    bag_items = {item["item_id"] for row in rows for item in row.get("items", [])} | {
        item for row in rows for item in row.get("profession_items", {}).values()
    }
    with ExitStack() as stack:
        mapping, staged = stage_companions(
            stack, configs, outputs, profiles, pack.get("combat_targets", []), bag_items
        )
        stage = stack.enter_context(staged_toml(output, document))
        _, primary, combined = load_profile(
            [stage, *(mapping.get(path, path) for path in configs[1:])]
        )
        parsed = parse_missions(combined["quest"])
        if set(parsed) != previous.keys() | added or any(
            parsed[key]
            != replace(
                rule,
                movement_checkpoint=parsed[key].movement_checkpoint
                if key in upgraded
                else rule.movement_checkpoint,
                auto_accept_next=successors.get(key, rule.auto_accept_next),
                choice_prerequisite=choices.get(key, rule.choice_prerequisite),
                choice_alternative=key in choices or rule.choice_alternative,
            )
            for key, rule in previous.items()
            if key not in replaced
        ):
            raise ValueError("Route composition changed an unrelated mission")
        scenes = {
            scene.class_id: scene for scene in (primary, *combined["extra_scenes"])
        }
        verify_geometry(
            pack.get("approaches", []), parsed, added | upgraded, combined, scenes
        )
        if bag_items:
            profiles["bag"] = str(outputs["bag"])
            stage = stack.enter_context(staged_toml(output, document))
        publish_profiles((*staged, (stage, output)))
    result = {"added": sorted(added - replaced), "loaded": len(parsed)}
    if replaced:
        result["replaced"] = sorted(replaced)
    return result


def main(argv=None):
    """Compile the selected route pack from the local release and world layers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World owner first, then support layers",
    )
    for option in ("pack", "apk", "schema", "world-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--bag-output", type=Path)
    parser.add_argument("--combat-output", type=Path)
    args = parser.parse_args(argv)
    outputs = {
        name: getattr(args, f"{name}_output") for name in ("world", "bag", "combat")
    }
    outputs = {
        name: path.resolve() if path is not None else None
        for name, path in outputs.items()
    }
    result = attach(
        [path.resolve() for path in args.config],
        read_profile_document(args.pack),
        args.apk,
        args.schema,
        outputs,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
