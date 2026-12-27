"""Mount seasonal hunts, private trials and treasure work on the existing winter calendar."""

import argparse
import json
from collections import defaultdict
from contextlib import ExitStack
from math import dist
from pathlib import Path
from typing import Annotated, Self

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_guild_commissions import check_approach, dictionary_point
from attach_quest_anniversary import festival_rewards
from attach_quest_attuned import contact
from attach_quest_defeats import append_scene_actors, staged_toml, trial_points
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from attach_quest_route_cases import stage_companions
from attach_quest_timed_encounters import checked_rooms
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pydantic import Field, FiniteFloat, model_validator

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point, Window
from pwm.game.global_combat import parse_combat
from pwm.game.global_flight import practice_air_move, practice_surface
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions, register_copy_route
from pwm.game.navigation import wire_height


class Winter(Model):
    """One local program shared with the home visits."""

    coordinator: Id
    server_id: Id
    scene: Id
    offer_window: Window


class Hunt(Model):
    """Horizontal correction from the native airborne marker to a takeoff pad."""

    id: Id
    offset: Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]


class Trial(Model):
    """Private template and an authored identity for the hostile actor."""

    id: Id
    scene: Id
    room: Id
    arena: Point
    enemy: Id


class Dig(Model):
    """Use a mounted dig site without copying its inventory policy."""

    id: Id
    source: Id


class WinterTrials(Model):
    """Validated list of contracts in the winter activity."""

    actor_base: Id
    aircraft: Id
    air_hp: Id
    arena_hp: Id
    hunts: list[Hunt]
    episodes: list[Trial]
    dig: Dig

    @property
    def ids(self):
        """Return the set of mission IDs contributed by this layer."""
        return {entry.id for entry in (*self.hunts, *self.episodes, self.dig)}

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Reserve one contract per ID and one roster per private room."""
        if len(self.ids) != len(self.hunts) + len(self.episodes) + 1 or len(
            {entry.room for entry in self.episodes}
        ) != len(self.episodes):
            raise ValueError("Winter contracts and rooms must be unique")
        return self


def admission(key, logic, source, link, rule):
    """Check independent manual admission before applying the local event window.

    Args:
        key: Mission ID.
        logic: Expected native objective kind.
        source: Mounted server table row.
        link: Client flag, successors and category.
        rule: Numeric limit record.

    Returns:
        Positive native minimum level.

    Raises:
        ValueError: A local invitation would bypass a required dependency.
    """
    if (
        link != (False, {}, (8, logic))
        or any(int(source[field]) for field in ("AutoAccept", "AutoComit"))
        or any(int(source[field]) > 0 for field in ("LogicID1", "LogicID2"))
        or rule["m_LowLevel"] <= 0
        or rule["m_IsLoop"] != 1
        or any(
            parent > 0 for name in ("m_PreMisIDAnd", "m_PreMisIDOr", "m_PreMisIDNot") for parent in rule.get(name, ())
        )
    ):
        raise ValueError(f"Unexpected winter admission or chain for mission {key}")
    return rule["m_LowLevel"]


def encounter_binding(episode, route, marker):
    """Resolve the public gate, including trials that mark the enemy instead of the host.

    Args:
        episode: Authored encounter.
        route: Numeric copy route.
        marker: Corresponding localized objective.

    Returns:
        Public actor model and native position.

    Raises:
        ValueError: The gate and displayed objective do not describe the same visit.
    """
    host = route["m_EnterNpcDataID"]
    native = tuple(route["m_EnterPos" + axis] for axis in "XYZ")
    if (
        route["m_SceneID"] != episode.room
        or route["m_EnterSceneID"] != episode.scene
        or route["m_EnterNpcIsFly"]
        or int(marker["TarNpcSceneID0"]) != episode.scene
        or int(marker["TarPosIsFly0"])
        or host <= 0
        or host == episode.enemy
        or int(marker["TarNpcDataID0"]) not in (host, episode.enemy)
        or dist(native, dictionary_point(marker, "Tar", "0")) > 0.02
    ):
        raise ValueError(f"Unmatched personal encounter for mission {episode.id}")
    return host, native


def catalog(root, apk, schema, pack, balance, professions):
    """Match each contract to the native type, admission, count and payment.

    Args:
        root: Mounted release.
        apk: Local numeric table source.
        schema: Table field description.
        pack: Validated winter bindings.
        balance: Existing author reward plan.
        professions: Profession indices enabled in the composed world.

    Returns:
        Native objective metadata and checked payment by mission ID.

    Raises:
        ValueError: Types, target counters or actor selectors disagree.
    """
    sources, links = read_mission_server_rows(root), read_mission_links(root)
    counts, markers = progress_counts(root, pack.ids), read_mission_contacts(root, pack.ids)
    tables = load_tables(
        apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisBonus", "MisKillMonster", "MisCopyScene")
    )
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    kinds = {h.id: (2, "defeat") for h in pack.hunts}
    kinds.update({e.id: (7, "combat_encounter") for e in pack.episodes})
    kinds[pack.dig.id] = (31, "dig_treasure")
    resolved = {}
    for key, (logic, kind) in kinds.items():
        source, marker, goal = sources[key], markers[key], goals[key]
        rule = tables["MisLimit"][0][int(source["LimitID"])]
        level = admission(key, logic, source, links[key], rule)
        if goal.kind != kind or counts[key] != (goal.counts or [1]) or len(counts[key]) != 1:
            raise ValueError(f"Native target count or action changed for mission {key}")
        selector = int(source["LogicID0"])
        if logic == 2:
            enemy = tables["MisKillMonster"][0][selector]["m_MonsterDataID"]
            if int(marker["TarNpcDataID0"]) != enemy or int(marker["TarPosIsFly0"]) != 1:
                raise ValueError(f"Different aerial opponent for mission {key}")
        bonus = int(source["BonusID"])
        pay = festival_rewards(
            bonus, tables["MisBonus"][0][bonus], professions, balance.payouts[goal.pay].model_dump(exclude_none=True)
        )
        route = tables["MisCopyScene"][0][selector] if logic == 7 else None
        resolved[key] = (level, counts[key][0], pay, marker, route)
    return resolved


def coordinator(scene, calendar, resolved, attributes):
    """Verify every invitation against the single existing NPC on the public map.

    Args:
        scene: Public staging city.
        calendar: Shared contact and offer interval.
        resolved: Contracts from the resource tables.
        attributes: Native NPC attributes.

    Returns:
        Trusted interaction area of the verified winter actor.

    Raises:
        ValueError: A contact is absent, duplicated or attached to the wrong city.
    """
    actors = [npc for npc in scene.npcs if npc.data_id == calendar.coordinator or npc.server_id == calendar.server_id]
    data = attributes[calendar.coordinator]
    if len(actors) != 1:
        raise ValueError("Install the shared winter coordinator exactly once before the trials")
    actor = actors[0]
    for key, (_, _, _, marker, _) in resolved.items():
        if (
            actor.server_id != calendar.server_id
            or actor.data_id != calendar.coordinator
            or actor.force != 1
            or actor.level != int(data["Level"])
            or int(marker["ComitNpcSceneID"]) != scene.class_id
            or int(marker["ComitNpcDataID"]) != actor.data_id
            or int(marker["ComitIsFly"])
            or grounded_position(scene, dictionary_point(marker, "Comit")) != actor.position
        ):
            raise ValueError(f"Winter coordinator mismatch for mission {key}")
    radius = float(data["DialogRadius"])
    check_approach(scene, actor.position, radius)
    return contact(actor, radius)


def air_formation(scene, marker, correction, count):
    """Find a dry launch pad and check each opponent at actual takeoff height.

    Args:
        scene: Authoritative public terrain.
        marker: Native airborne target.
        correction: Authored horizontal displacement near the target.
        count: Required number of distinct opponents.

    Returns:
        Five coordinates in a small cross around the verified launch point.

    Raises:
        ValueError: A pad or flight path is outside supported terrain.
    """
    if count != 5 or scene.class_id != int(marker["TarNpcSceneID0"]):
        raise ValueError("An aerial formation needs five actors above its own city")
    x, y, z = dictionary_point(marker, "Tar", "0")
    x, z = x + correction[0], z + correction[1]
    floor = practice_surface(scene.ground, (x, y, z), highest=True)
    if floor is None:
        raise ValueError("No solid surface below the aerial event")
    pad = grounded_position(scene, floor)
    check_approach(scene, pad, 0.65)
    center = (pad[0], wire_height(pad[1] + 2.0), pad[2])
    if not practice_air_move(scene.ground, pad, center, highest=True):
        raise ValueError("The winter takeoff is blocked")
    points = []
    for dx, dz in ((0, 0), (0.9, 0.9), (0.9, -0.9), (-0.9, 0.9), (-0.9, -0.9)):
        point = (wire_height(x + dx), center[1], wire_height(z + dz))
        if not practice_air_move(scene.ground, center, point, highest=True):
            raise ValueError("No valid flight path toward a winter opponent")
        points.append(point)
    return points


def treasure_action(templates, dig, count, level):
    """Use one real dig transaction per step without handing out free maps.

    Args:
        templates: Existing mission definitions indexed by ID.
        dig: Chosen local map source.
        count: Number of successful digs.
        level: Minimum level of the winter assignment.

    Returns:
        Action and the higher of the map and event admission levels.

    Raises:
        ValueError: The map would not be available through ordinary gameplay.
    """
    reference = templates[dig.source]
    operation = reference["action"].get("item_operation", {})
    if (
        operation.get("kind") != "dig_treasure"
        or operation.get("count_by") != "operations"
        or operation.get("issue_at_accept")
        or not reference.get("repeat_daily")
    ):
        raise ValueError("A winter dig requires an established repeatable treasure operation")
    return {"item_operation": {**operation, "count": count}}, max(level, reference["access"]["min_level"])


class WinterRoster:
    """Reserve seasonal actor IDs and positions across both hunts and private arenas."""

    def __init__(self, base, scenes, attributes):
        """Collect existing actor IDs and local combat data.

        Args:
            base: Lower bound of seasonal server IDs.
            scenes: All mounted and newly composed scenes.
            attributes: Native actor templates indexed by model.
        """
        self.base = base
        self.attributes = attributes
        self.occupied = {a.server_id for scene in scenes for a in scene.npcs}
        self.actors = defaultdict(list)
        self.targets = []

    def place(self, key, index, room, model, point, hp=None):
        """Reserve an actor at a free position and register a mission-bound enemy when needed.

        Args:
            key: Owning contract.
            index: Local slot reserved within that contract.
            room: Public city or private arena.
            model: Native actor template.
            point: Walkable or flyable position.
            hp: Hit points for an enemy or None for a host.

        Returns:
            Unique server ID used for this actor.

        Raises:
            ValueError: Invalid actor, template or location.
        """
        number = self.base + key * 16 + index
        data = self.attributes[model]
        force = int(data["ForceId"])
        if (
            not 0 <= index < 16
            or number in self.occupied
            or any(dist(a.position, point) < 0.3 for a in (*room.npcs, *self.actors[room.class_id]))
            or (hp is None and force != 1)
            or (hp is not None and (force not in (2, 3) or int(data["CombatNPC"]) != 1))
        ):
            raise ValueError(f"Invalid winter actor {model} in {room.class_id} for mission {key}")
        self.actors[room.class_id].append(SceneNpc(number, model, point, int(data["Level"]), force))
        self.occupied.add(number)
        if hp is not None:
            self.targets.append(
                {"scene_class": room.class_id, "server_id": number, "hp": hp, "experience": 0, "requires_mission": key}
            )
        return number


def private_trial(roster, entry, scene, room, details, professions, hp):
    """Connect a reachable gate to a full roster in one private room.

    Args:
        roster: Shared actor registry.
        entry: Configured arena encounter.
        scene: City containing the host.
        room: Private scene for the mission.
        details: Resolved admission, objective and map binding.
        professions: Eligible professions.
        hp: Authored enemy health.

    Returns:
        Copy objective with a checked route back to the host.
    """
    level, count, _, marker, route = details
    actor, native = encounter_binding(entry, route, marker)
    gate = grounded_position(scene, native)
    radius = float(roster.attributes[actor]["DialogRadius"])
    check_approach(scene, gate, radius)
    roster.place(entry.id, 0, scene, actor, gate)
    enemies = [
        roster.place(entry.id, index, room, entry.enemy, point, hp)
        for index, point in enumerate(trial_points(room, count), 1)
    ]
    return {
        "copy_scene": {
            "scene_class": room.class_id,
            "min_level": level,
            "professions": sorted(professions),
            "entry_area": {"position": list(gate), "radius": radius},
            "excluded_missions": [],
            "defeat_targets": enemies,
            "return_position": list(gate),
        }
    }


def stage(world, pack, calendar, root, scenes, professions, resolved):
    """Place checked aerial formations and gate each private fight at its own entrance.

    Args:
        world: Relocated document to extend without touching the old profile.
        pack: Winter contract rules.
        calendar: Shared contact and offer interval.
        root: Mounted release.
        scenes: Installed scenes indexed by class.
        professions: Available character professions.
        resolved: Verified native contacts and rewards.

    Returns:
        New combat targets and item IDs needed in the bag.
    """
    profiles = world["scenario"]["profiles"]
    scene = scenes[calendar.scene]
    templates = {row["mission_id"]: row for row in profiles["quest"]}
    rooms = checked_rooms(root, pack, scenes, profiles)
    city = next(
        r
        for r in (profiles["scene"], *profiles["extra_scene"])
        if isinstance(r, dict) and r["class_id"] == scene.class_id
    )
    policy = {"aircraft_id": pack.aircraft, "professions": sorted(professions), "highest_surface": True}
    if "practice_flight" in city and city["practice_flight"] != policy:
        raise ValueError("The winter hunt conflicts with an existing flight policy")
    city["practice_flight"] = policy
    models = {calendar.coordinator, *(episode.enemy for episode in pack.episodes)}
    models.update(resolved[episode.id][-1]["m_EnterNpcDataID"] for episode in pack.episodes)
    models.update(int(resolved[hunt.id][3]["TarNpcDataID0"]) for hunt in pack.hunts)
    attributes = localized_rows(root, "NpcAttr", models, ("Level", "ForceId", "CombatNPC", "DialogRadius"))
    host = coordinator(scene, calendar, resolved, attributes)
    roster = WinterRoster(pack.actor_base, scenes.values(), attributes)
    items = set()
    for entry in (*pack.episodes, *pack.hunts, pack.dig):
        key = entry.id
        level, count, pay, marker, _ = resolved[key]
        if isinstance(entry, Trial):
            action = private_trial(roster, entry, scene, rooms[entry.room], resolved[key], professions, pack.arena_hp)
        elif isinstance(entry, Hunt):
            enemy = int(marker["TarNpcDataID0"])
            for index, point in enumerate(air_formation(scene, marker, entry.offset, count)):
                roster.place(key, index, scene, enemy, point, pack.air_hp)
            action = {
                "loot": {
                    "npc_data_id": enemy,
                    "count": count,
                    "per_defeat": 1,
                    "personal_targets": True,
                    "airborne": True,
                }
            }
        else:
            action, level = treasure_action(templates, entry, count, level)
        row = {
            "mission_id": key,
            "scene_class": scene.class_id,
            "prerequisite_id": {"json_null": True},
            "npc": host,
            "turn_in_npc": host,
            "action": action,
            "access": {"min_level": level},
            "offer_window": calendar.offer_window.model_dump(),
            "repeat_daily": True,
            **pay,
        }
        profiles["quest"].append(tomlkit.item(row))
        items.update(item["item_id"] for item in row.get("items", ()))
    append_scene_actors(world, roster.actors)
    return roster.targets, items


@cache_catalog_reads()
def attach(configs, policy, winter, apk, schema, output, companions):
    """Validate the composed server profile before publishing new local layers.

    Args:
        configs: World owner followed by the installed supports.
        policy: Trial inventory and authored arena rules.
        winter: Shared offer calendar and host.
        apk: Local numeric table source.
        schema: Table field description.
        output: New world file.
        companions: Target paths for the combat and bag layers.

    Returns:
        New IDs, total mission count and the number of registered enemy actors.
    """
    calendar = Winter.model_validate(read_profile_document(winter)["winter"])
    pack = WinterTrials.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(read_profile_document(policy.with_name("quest-balance.toml")))
    launch, primary, options = load_profile(configs)
    scenes = {s.class_id: s for s in (primary, *options["extra_scenes"])}
    before = parse_missions(options["quest"])
    if (
        pack.ids & before.keys()
        or calendar.scene not in scenes
        or pack.dig.source not in before
        or any(entry.scene != calendar.scene for entry in pack.episodes)
    ):
        raise ValueError("The winter activity needs its original city, fresh missions and a working dig rule")
    root = Path(launch["game_profession_cdn_root"])
    professions = {i for i, _ in options["creation_models"]}
    resolved = catalog(root, apk, schema, pack, balance, professions)
    world = relocate_document(configs[0], output.parent, arguments=launch)
    with cache_route_searches():
        targets, items = stage(world, pack, calendar, root, scenes, professions, resolved)
    profiles = world["scenario"]["profiles"]
    with ExitStack() as stack:
        mapping, staged = stage_companions(stack, configs, companions, profiles, targets, items)
        layer = stack.enter_context(staged_toml(output, world))
        _, primary, loaded = load_profile([layer, *(mapping.get(path, path) for path in configs[1:])])
        parsed = parse_missions(loaded["quest"])
        if parsed.keys() != before.keys() | pack.ids or any(parsed[k] != v for k, v in before.items()):
            raise ValueError("An existing contract was changed by the winter program")
        mounted = {s.class_id: s for s in (primary, *loaded["extra_scenes"])}
        parse_combat(loaded["combat"], mounted, parsed)
        events, returns = {}, {}
        for episode in pack.episodes:
            register_copy_route(parsed[episode.id], mounted, events, returns)
        if items:
            profiles["bag"] = str(companions["bag"])
            layer = stack.enter_context(staged_toml(output, world))
        publish_profiles((*staged, (layer, output)))
    return {"added": sorted(pack.ids), "loaded": len(parsed), "targets": len(targets)}


def main():
    """Compile the selected winter program against the current profile."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World owner first, then support")
    for option in ("pack", "winter", "apk", "schema", "output", "bag-output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    companions = {"bag": args.bag_output.resolve(), "combat": args.combat_output.resolve()}
    print(
        json.dumps(
            attach(
                [c.resolve() for c in args.config],
                args.pack,
                args.winter,
                args.apk,
                args.schema,
                args.output.resolve(),
                companions,
            )
        )
    )


if __name__ == "__main__":
    main()
