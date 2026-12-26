"""Install a verified survey followed by one delayed personal fight."""

import argparse
import json
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_guild_commissions import dictionary_point
from attach_quest_attuned import contact
from attach_quest_defeats import (
    CONTACT_RADIUS,
    append_scene_actors,
    combat_output_owner,
    staged_toml,
    trial_points,
)
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_encounter_episodes import add_rooms
from attach_quest_progression_levels import grounded_position, publish_profiles
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_flight import practice_air_move, practice_surface
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.navigation import wire_height


class SurveyEncounterPack(Model):
    """Provide dry alternatives for unsupported original approach markers."""

    survey: Id
    encounter: Id
    scene: Id
    room: Id
    actor_base: Id
    enemy_hp: Id
    aircraft: Id
    observation: Point
    entrance: Point
    arena: Point


def resolve_source(root, apk, schema, pack, balance):
    """Confirm the survey trigger, delayed copy and exact combat and delivery models."""
    ids = {pack.survey, pack.encounter}
    links = read_mission_links(root)
    refs = read_mission_server_rows(root)
    survey_ref, battle_ref = (refs[key] for key in (pack.survey, pack.encounter))
    counts = progress_counts(root, ids)
    contacts = read_mission_contacts(root, ids)
    survey_contact, battle_contact = contacts[pack.survey], contacts[pack.encounter]
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisCopyScene")
    )
    limits, copies = (tables[name][0] for name in ("MisLimit", "MisCopyScene"))
    conditions = [limits[int(ref["LimitID"])] for ref in (survey_ref, battle_ref)]
    parents = [
        {value for value in rule["m_PreMisIDOr"] if value > 0} for rule in conditions
    ]
    route = copies[int(battle_ref["LogicID0"])]
    report = int(battle_contact["ComitNpcDataID"])
    enemy = int(battle_contact["TarNpcDataID0"])
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    if (
        pack.survey == pack.encounter
        or links[pack.survey] != (False, {"NextMisID0": pack.encounter}, (4, 5))
        or links[pack.encounter][0]
        or links[pack.encounter][2] != (4, 7)
        or tuple(
            map(
                int,
                (
                    survey_ref["AutoAccept"],
                    survey_ref["AutoComit"],
                    battle_ref["AutoAccept"],
                    battle_ref["AutoComit"],
                ),
            )
        )
        != (0, 1, 1, 0)
        or int(survey_ref["EventTriggerID"]) != pack.survey
        or parents != [set(), {pack.survey}]
        or any(
            rule["m_IsLoop"] > 0
            or any(
                value > 0
                for key in ("m_PreMisIDAnd", "m_PreMisIDNot")
                for value in rule[key]
            )
            for rule in conditions
        )
        or counts != {key: [1] for key in ids}
        or route["m_EnterSceneID"] != pack.scene
        or route["m_SceneID"] != pack.room
        or int(survey_contact["TarNpcSceneID0"]) != pack.scene
        or int(survey_contact["TarPosIsFly0"]) != 1
        or int(battle_contact["TarNpcSceneID0"]) != pack.room
        or int(battle_contact["ComitNpcSceneID"]) != pack.scene
        or route["m_EnterNpcIsFly"]
        or min(route["m_EnterNpcDataID"], report, enemy) <= 0
        or goals[pack.survey].kind != "survey"
        or goals[pack.encounter].kind != "combat_encounter"
    ):
        raise ValueError(
            "The survey and its delayed encounter no longer match their source"
        )
    return (
        route["m_EnterNpcDataID"],
        report,
        enemy,
        dictionary_point(battle_contact, "Comit"),
        [max(1, rule["m_LowLevel"]) for rule in conditions],
        [
            balance.payouts[goals[key].pay].model_dump(exclude_none=True)
            for key in (pack.survey, pack.encounter)
        ],
        goals[pack.survey].radius,
    )


def stage(root, pack, source, resolved, profiles, professions, occupied):
    """Verify approaches and prepare stable contacts plus one personal adversary."""
    (
        giver_id,
        report_id,
        enemy_id,
        report_hint,
        (survey_level, fight_level),
        (survey_pay, fight_pay),
        radius,
    ) = resolved
    room_payload = next(
        row for row in profiles["extra_scene"] if row["class_id"] == pack.room
    )
    spawn = grounded_position(source, pack.arena)
    room_payload.update(
        spawn=list(spawn),
        safe_point_fallback=list(spawn),
        move_speed=source.move_speed or 3.6,
    )
    room = Scene(
        pack.room,
        spawn,
        exit_to=pack.scene,
        personal_copy=True,
        require_ground_contact=True,
        ground=source.ground,
        ground_mesh=source.ground_mesh,
        move_speed=source.move_speed or 3.6,
    )
    attrs = localized_rows(
        root,
        "NpcAttr",
        {giver_id, report_id, enemy_id},
        ("Level", "CombatNPC", "ForceId"),
        integers=True,
    )
    actors = {pack.scene: [], pack.room: []}

    def place(slot, model, map_, hint, *, hostile=False):
        """Keep a mounted report actor or allocate its checked original model."""
        data = attrs[model]
        force = int(data["ForceId"])
        compatible = (
            force in (2, 3) and int(data["CombatNPC"]) == 1 if hostile else force == 1
        )
        if not compatible:
            raise ValueError(f"Unexpected allegiance for survey actor {model}")
        point = grounded_position(map_, hint)
        matches = [actor for actor in map_.npcs if actor.data_id == model]
        if matches:
            if (
                len(matches) != 1
                or tuple(map(wire_height, matches[0].position)) != point
            ):
                raise ValueError(f"Survey actor {model} is already assigned elsewhere")
            return matches[0]
        if pack.actor_base + slot in occupied:
            raise ValueError(
                f"Survey actor ID {pack.actor_base + slot} is already in use"
            )
        npc = SceneNpc(
            pack.actor_base + slot,
            model,
            point,
            int(data["Level"]),
            int(data["ForceId"]),
        )
        actors[map_.class_id].append(npc)
        occupied.add(npc.server_id)
        return npc

    flight = {
        "aircraft_id": pack.aircraft,
        "professions": professions,
        "highest_surface": True,
    }
    source_profile = next(
        row for row in profiles["extra_scene"] if row["class_id"] == pack.scene
    )
    if (
        "practice_flight" in source_profile
        and source_profile["practice_flight"] != flight
    ):
        raise ValueError(f"Scene {pack.scene} already has a different flight policy")
    source_profile["practice_flight"] = flight
    observation = tuple(map(wire_height, pack.observation))
    surface = practice_surface(source.ground, observation, highest=True)
    if surface is None:
        raise ValueError(
            "Airborne survey requires a flight surface under its observation"
        )
    launch = grounded_position(source, surface)
    if not practice_air_move(source.ground, launch, observation, highest=True):
        raise ValueError(
            "No authorized flight step can enter the observation from its takeoff point"
        )
    giver = place(0, giver_id, source, pack.entrance)
    reporter = place(1, report_id, source, report_hint)
    enemy = place(2, enemy_id, room, next(trial_points(room, 1)), hostile=True)
    survey = {
        "mission_id": pack.survey,
        "scene_class": pack.scene,
        "npc": {"json_null": True},
        "prerequisite_id": {"json_null": True},
        "access": {"min_level": survey_level},
        "action": {
            "survey": {
                "position": list(observation),
                "radius": radius,
                "airborne": True,
            }
        },
        "auto_accept_next": pack.encounter,
        **survey_pay,
    }
    fight = {
        "mission_id": pack.encounter,
        "scene_class": pack.scene,
        "prerequisite_id": pack.survey,
        "npc": contact(giver, CONTACT_RADIUS),
        "turn_in_npc": contact(reporter, CONTACT_RADIUS),
        "action": {
            "copy_scene": {
                "scene_class": pack.room,
                "min_level": fight_level,
                "professions": professions,
                "excluded_missions": [],
                "defeat_targets": [enemy.server_id],
                "return_position": list(giver.position),
            }
        },
        **fight_pay,
    }
    with cache_route_searches():
        route_to(source, source.spawn, MissionArea(launch, 0.3), dry_only=True)
        enter = contact_point(source, launch, giver, CONTACT_RADIUS)
        contact_point(source, enter, reporter, CONTACT_RADIUS)
    target = {
        "scene_class": pack.room,
        "server_id": enemy.server_id,
        "hp": pack.enemy_hp,
        "experience": 0,
        "requires_mission": pack.encounter,
    }
    return [survey, fight], actors, target


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Stage both layers and publish only a validated extension of the loaded world."""
    owner = configs[0]
    combat_owner = combat_output_owner(configs, output, combat_output)
    pack = SurveyEncounterPack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    source = resolve_source(root, apk, schema, pack, balance)
    installed = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    if {pack.survey, pack.encounter} & installed.keys() or pack.room in scenes:
        raise ValueError("The survey or its room is already installed")
    world = relocate_document(owner, output.parent, arguments=launch)
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    profile = world["scenario"]["profiles"]
    add_rooms(profile, scenes, root, {pack.room: pack.scene})
    professions = sorted({key for key, _ in options["creation_models"]})
    occupied = {actor.server_id for map_ in scenes.values() for actor in map_.npcs}
    rules, actors, target = stage(
        root, pack, scenes[pack.scene], source, profile, professions, occupied
    )
    profile["quest"].extend(tomlkit.item(row) for row in rules)
    append_scene_actors(world, actors)
    combat_profile = combat["scenario"]["profiles"]["combat"]
    combat_profile["targets"] = [*combat_profile.get("targets", []), target]
    with (
        staged_toml(output, world) as first,
        staged_toml(combat_output, combat) as second,
    ):
        layers = [
            first if file == owner else second if file == combat_owner else file
            for file in configs
        ]
        _, scene, reloaded = load_profile(layers)
        mounted = parse_missions(reloaded["quest"])
        if mounted.keys() != installed.keys() | {pack.survey, pack.encounter} or any(
            mounted[key] != prior for key, prior in installed.items()
        ):
            raise ValueError(
                "Survey and encounter staging changed an installed mission"
            )
        parse_combat(
            reloaded["combat"],
            {map_.class_id: map_ for map_ in (scene, *reloaded["extra_scenes"])},
            mounted,
        )
        publish_profiles(((first, output), (second, combat_output)))
    return {
        "missions": [pack.survey, pack.encounter],
        "room": pack.room,
        "regular_total": len(mounted),
    }


def main():
    """Compile the selected survey encounter from mounted numeric inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--schema", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                args.config,
                args.pack,
                args.apk,
                args.schema,
                args.output,
                args.combat_output,
            )
        )
    )


if __name__ == "__main__":
    main()
