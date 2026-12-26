"""Install source-bound guild commissions in two relocated world profile layers."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from math import dist
from pathlib import Path
from typing import Annotated, Literal

import tomlkit
from acceptance_navigation import cache_route_searches, dry_step, route_to
from attach_quest_attuned import add_scene_profiles, contact
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_destinations import mounted_ground
from pwm.config.profile_fields import Distance, Id, IdKey, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MissionArea, parse_missions
from pwm.game.navigation import wire_height
from pydantic import Field, model_validator


class Family(Model):
    """Three combat and three rescue assignments with one typed copy route."""

    source: Id
    scene: Id
    fights: Annotated[list[Id], Field(min_length=3, max_length=3)]
    rescues: Annotated[list[Id], Field(min_length=3, max_length=3)]


class Clear(Model):
    """Local admission and added waves for the separately typed clear objective."""

    id: Id
    scene: Id
    logic: Id
    supports: Annotated[list[Id], Field(min_length=2, max_length=3)]


class Placement(Model):
    """Apply individually reviewed corrections to unsupported source markers."""

    entry: Point | None = None
    target: Point | None = None


class CommissionPack(Model):
    """Reviewed policy for the source-bound guild commission encounters."""

    base_scene: Id
    base_spawn: Point
    base_fallback_exit: Id
    activity_level: Id
    actor_base: Id
    fight_hp: Id
    rescue_hp: Id
    clear_hp: Id
    support_hp: Id
    daily_quota: Annotated[int, Field(gt=0, le=31)]
    duration_seconds: Annotated[int, Field(gt=0, le=3600)]
    contact_radius: Distance
    rescue_radius: Distance
    families: Annotated[list[Family], Field(min_length=5, max_length=5)]
    clear: Clear
    placements: dict[IdKey, Placement] = Field(default_factory=dict)

    @model_validator(mode="after")
    def distinct_ids(self):
        """Keep all encounter IDs and room classes unique in the authored package."""
        entries = [
            self.clear.id,
            *(key for g in self.families for key in (*g.fights, *g.rescues)),
        ]
        rooms = [self.clear.scene, *(g.scene for g in self.families)]
        if (
            len(set(entries)) != len(entries)
            or len(set(rooms)) != len(rooms)
            or self.base_scene in rooms
        ):
            raise ValueError(
                "A guild commission must have one authored assignment and room family"
            )
        if set(map(int, self.placements)) - set(entries):
            raise ValueError(
                "Placement correction references a mission outside the pack"
            )
        return self


@dataclass(frozen=True)
class Encounter:
    """Independent source projections for an issued encounter's entrance and target."""

    mission_id: int
    kind: Literal["fight", "rescue", "clear"]
    entry_scene: int
    entry_actor: int
    entry_hint: tuple[float, float, float]
    scene_class: int
    target_actor: int
    target_hint: tuple[float, float, float]


def dictionary_point(row, prefix, suffix=""):
    """Read one XYZ tuple without replacing it with another contact's position.

    Args:
        row: Mounted localized dictionary record after parity validation.
        prefix: Contact category, such as Acept, Comit or Tar.
        suffix: Target slot suffix or empty for a board contact.

    Returns:
        The contact's three numeric coordinates.
    """
    return tuple(float(row[f"{prefix}Pos{axis}{suffix}"]) for axis in "XYZ")


def resolve_copy(key, family, source, detail):
    """Resolve the typed copy entrance separately from the dictionary target.

    Args:
        key: Server mission selector.
        family: Expected group of routes and objective kinds.
        source: Embedded MisCopyScene row resolved through MisBase.
        detail: Matching localized MisDictionary row.

    Returns:
        Latest source identifiers and distinct stage coordinates.

    Raises:
        ValueError: A typed entrance, scene or goal actor differs from the reviewed inputs.
    """
    kind = "fight" if key in family.fights else "rescue"
    if (
        source["m_EnterSceneID"] != family.source
        or source["m_SceneID"] != family.scene
        or source["m_EnterNpcDataID"] != (20313 if kind == "fight" else 20312)
        or source["m_EnterNpcIsFly"] != 0
        or int(detail["TarNpcSceneID0"]) != family.scene
        or int(detail["TarNpcDataID0"]) != 20314
        or int(detail["TarPosIsFly0"]) != 0
    ):
        raise ValueError(
            f"Guild commission {key} disagrees with its typed copy route or target"
        )
    return Encounter(
        key,
        kind,
        family.source,
        source["m_EnterNpcDataID"],
        tuple(source[f"m_EnterPos{axis}"] for axis in "XYZ"),
        family.scene,
        int(detail["TarNpcDataID0"]),
        dictionary_point(detail, "Tar", "0"),
    )


def read_encounters(root, apk, schema, pack):
    """Verify mission type, one repeatable stage, board contact and entry for every ID.

    Args:
        root: Mounted resources shared by the launch profiles.
        apk: Local numeric table source package.
        schema: Matching numeric field definitions.
        pack: Reviewed operator policy with the independent family routes.

    Returns:
        Board contact ID and position, and ordered resolved encounter specs.

    Raises:
        ValueError: The current local tables disagree with the claimed commission shape.
    """
    clear = pack.clear
    keys = {
        clear.id,
        *(key for family in pack.families for key in (*family.fights, *family.rescues)),
    }
    links, refs = read_mission_links(root), read_mission_server_rows(root)
    details = read_mission_contacts(root, keys)
    tables = load_tables(
        apk,
        schema.read_text(encoding="utf-8-sig"),
        ("MisCopyScene", "MisLimit", "GuildAutoSearchNpc"),
    )
    copies, limits = (tables[name][0] for name in ("MisCopyScene", "MisLimit"))
    board = int(details[clear.id]["AceptNpcDataID"])
    point = dictionary_point(details[clear.id], "Acept")
    located = tables["GuildAutoSearchNpc"][0][board]
    if (
        board != 3373
        or dist(point, tuple(located[f"m_Pos{axis}"] for axis in "xyz")) > 0.02
    ):
        raise ValueError("The guild manager's mounted and embedded contact differs")
    if progress_counts(root, keys) != {key: [1] for key in keys}:
        raise ValueError(
            "Guild commissions require one outer progress slot per mission"
        )
    for key in sorted(keys):
        detail, ref = (
            details[key],
            {name: int(value) for name, value in refs[key].items()},
        )
        limit = limits[ref["LimitID"]]
        if (
            links[key] != (False, {}, (7, 10 if key == clear.id else 7))
            or ref["BonusID"] != -1
            or ref["ScriptID"] != -1
            or ref["EventTriggerID"] != -1
            or ref["AutoAccept"]
            or ref["AutoComit"]
            or ref["LogicID0"] <= 0
            or ref["LogicID1"] != -1
            or ref["LogicID2"] != -1
            or ref["IsCanAbandon"] != int(key == clear.id)
            or limit["m_IsLoop"] != 1
            or limit["m_LowLevel"] > pack.activity_level
            or any(
                value > 0
                for name in ("m_PreMisIDAnd", "m_PreMisIDOr", "m_PreMisIDNot")
                for value in limit[name]
            )
            or any(
                int(detail[f"{prefix}NpcSceneID"]) != pack.base_scene
                or int(detail[f"{prefix}NpcDataID"]) != board
                or int(detail[f"{prefix}IsFly"]) != 0
                or dictionary_point(detail, prefix) != point
                for prefix in ("Acept", "Comit")
            )
        ):
            raise ValueError(
                f"Guild commission {key} disagrees with its daily admission or board contact"
            )
    encounters = [
        resolve_copy(key, family, copies[int(refs[key]["LogicID0"])], details[key])
        for family in pack.families
        for key in (*family.fights, *family.rescues)
    ]
    detail = details[clear.id]
    if (
        int(refs[clear.id]["LogicID0"]) != clear.logic
        or int(detail["TarNpcSceneID0"]) != clear.scene
        or int(detail["TarNpcDataID0"]) != 20305
        or int(detail["TarPosIsFly0"]) != 0
    ):
        raise ValueError("The separately typed guild clear objective has changed")
    encounters.append(
        Encounter(
            clear.id,
            "clear",
            pack.base_scene,
            board,
            point,
            clear.scene,
            int(detail["TarNpcDataID0"]),
            dictionary_point(detail, "Tar", "0"),
        )
    )
    return board, point, encounters


def checked_scenes(root, pack, encounters, installed):
    """Mount the actual base and copy terrain while retaining existing public sources.

    Args:
        root: Mounted local resources.
        pack: Base map and fallback policy.
        encounters: Validated source routes.
        installed: Runtime scenes already present in the base profiles.

    Returns:
        Runtime scenes by class and new inline definitions to append to the map.

    Raises:
        ValueError: A managed class collides with existing content or its catalog role differs.
    """
    sources = {spec.entry_scene for spec in encounters}
    copies = {spec.scene_class: spec.entry_scene for spec in encounters}
    new = copies.keys() | {pack.base_scene}
    if new & installed.keys() or sources - (installed.keys() | new):
        raise ValueError(
            "The current profile has conflicting copy classes or is missing an entrance map"
        )
    columns = (
        "ScenePolesInfo",
        "Type",
        "CopySceneID",
        "SourceSceneClass",
        "Near_SceneID",
        "Entry_x",
        "Entry_y",
        "Entry_z",
    )
    definitions = localized_rows(root, "SceneClass", new, columns)
    scenes, profiles = installed.copy(), []
    for scene_id in sorted(new):
        base = scene_id == pack.base_scene
        row = definitions[scene_id]
        master = int(row["SourceSceneClass"])
        if (
            int(row["Type"]) != (3 if base else 2)
            or not base
            and (
                int(row["CopySceneID"]) < 1
                or scene_id != pack.clear.scene
                and (
                    master not in (-1, copies[scene_id])
                    or master == -1
                    and int(row["Near_SceneID"]) != copies[scene_id]
                )
            )
        ):
            raise ValueError(f"Scene {scene_id} has a different catalog role or origin")
        path, ground = mounted_ground(root, row, scene_id)
        if base:
            hint, origin = pack.base_spawn, pack.base_fallback_exit
        elif scene_id == pack.clear.scene:
            hint, origin = tuple(float(row[f"Entry_{axis}"]) for axis in "xyz"), copies[scene_id]
        else:
            origin = copies[scene_id]
            spec = next(spec for spec in encounters if spec.scene_class == scene_id)
            correction = pack.placements.get(str(spec.mission_id), Placement())
            hint = correction.target or spec.target_hint
        spawn = tuple(map(wire_height, ground.resolve_entry(hint)))
        scene = Scene(
            scene_id,
            spawn,
            ground=ground,
            require_ground_contact=True,
            exit_to=origin,
            move_speed=3.6,
        )
        if not scene.accepts_entry_position(spawn, scene.ground_profile):
            raise ValueError(f"Scene {scene_id} cannot assign the checked spawn")
        scenes[scene_id] = scene
        profiles.append(
            {
                "class_id": scene_id,
                "spawn": list(spawn),
                "safe_point_fallback": list(spawn),
                "exit_to": origin,
                "move_speed": 3.6,
                "ground_poles": str(path),
                "require_ground_contact": True,
            }
        )
    return scenes, profiles


def nearby(scene, anchor, occupied):
    """Choose one dry combat tile close enough for every basic attack.

    Args:
        scene: Destination whose geometry is checked.
        anchor: Confirmed point to approach without swimming.
        occupied: Slots reserved by the same encounter.

    Returns:
        Distinct reachable ground, typically an adjacent tile.

    Raises:
        ValueError: No suitable space exists around this encounter's target.
    """
    step = scene.ground.step
    x, y, z = anchor
    for ring in range(1, 5):
        distance = ring * step
        for dx, dz in ((distance, 0), (0, distance), (-distance, 0), (0, -distance)):
            try:
                point = grounded_position(scene, (x + dx, y, z + dz))
            except ValueError:
                continue
            if (
                point not in occupied
                and dist(anchor, point) <= 1.8
                and dry_step(scene, anchor, point)
            ):
                return point
    raise ValueError(
        f"Scene {scene.class_id} lacks a walkable position beside {anchor}"
    )


def check_approach(scene, point, radius):
    """Verify a return and outward walk from a supported public spawn or Safe.

    Args:
        scene: Current mounted entrance map.
        point: Confirmed ground beneath the encounter contact.
        radius: Interaction radius configured for the actor.

    Raises:
        ValueError: Neither supported approach can reach the contact and walk back.
    """
    stops = sorted(
        {tuple(scene.spawn), tuple(scene.recovery_point or scene.spawn)},
        key=lambda start: dist(start, point),
    )
    for start in stops:
        try:
            path = route_to(
                scene,
                start,
                MissionArea(point, radius),
                dry_only=True,
                max_positions=30_000,
            )
            route_to(
                scene,
                path[-1] if path else start,
                MissionArea(start, radius),
                dry_only=True,
                max_positions=30_000,
            )
            return
        except AssertionError:
            continue
    raise ValueError(f"Scene {scene.class_id} has no checked round trip to {point}")


def stage_encounters(pack, encounters, scenes, attributes, giver, balance):
    """Build the authored encounter roster and native mission entries.

    Args:
        pack: Operator policy and individual terrain corrections.
        encounters: Source-bound placements and objective kinds.
        scenes: Mounted origin and destination terrain by class.
        attributes: Agreed numeric attributes for referenced NPC models.
        giver: Character-independent issuing and reporting actor.
        balance: Current independent quest payout tiers and objective assignments.

    Returns:
        New quest rows and combat targets, plus actors grouped by scene class.
    """
    slots = set()
    for scene in scenes.values():
        slots.update(actor.server_id for actor in scene.npcs)
    missions, attacks, actors = [], [], defaultdict(list)
    actors[pack.base_scene].append(giver)
    slots.add(giver.server_id)
    board = contact(giver, pack.contact_radius)
    goals = {key: goal for goal in balance.goals for key in goal.ids}
    for spec in encounters:
        key = spec.mission_id
        correction = pack.placements.get(str(key), Placement())
        origin, room = scenes[spec.entry_scene], scenes[spec.scene_class]
        entry = grounded_position(origin, correction.entry or spec.entry_hint)
        target = grounded_position(room, correction.target or spec.target_hint)
        check_approach(origin, entry, pack.contact_radius)
        offset = pack.actor_base + key * 16
        if spec.kind != "clear":
            gate = make_actor(
                offset, spec.entry_actor, entry, attributes, slots, enemy=False
            )
            if any(
                dist(prior.position, gate.position) <= pack.contact_radius
                for prior in (*origin.npcs, *actors[origin.class_id])
            ):
                raise ValueError(
                    f"Commission {key} entrance overlaps another reachable NPC"
                )
            actors[origin.class_id].append(gate)
        else:
            gate = giver
        first = make_actor(
            offset + 1, spec.target_actor, target, attributes, slots, enemy=True
        )
        actors[room.class_id].append(first)
        roster = [first]
        busy = {target}
        spawn = room.spawn if spec.kind == "clear" else nearby(room, target, busy)
        busy.add(spawn)
        finish = None
        if spec.kind == "rescue":
            finish = make_actor(
                offset + 2,
                spec.entry_actor,
                nearby(room, target, busy),
                attributes,
                slots,
                enemy=False,
            )
            actors[room.class_id].append(finish)
        elif spec.kind == "clear":
            for index, model in enumerate(pack.clear.supports, 2):
                point = nearby(room, target, busy)
                busy.add(point)
                actor = make_actor(
                    offset + index, model, point, attributes, slots, enemy=True
                )
                roster.append(actor)
                actors[room.class_id].append(actor)
        for actor in roster:
            route = route_to(
                room,
                spawn,
                MissionArea(actor.position, 1.0),
                dry_only=True,
                max_positions=300,
            )
            if not room.reaches_objective(
                route[-1] if route else spawn, MissionArea(actor.position, 1.0)
            ):
                raise ValueError(f"No reachable combat approach for {key}")
        if finish is not None:
            contact_point(room, spawn, finish, pack.rescue_radius)
        health = {
            "fight": pack.fight_hp,
            "rescue": pack.rescue_hp,
            "clear": pack.clear_hp,
        }[spec.kind]
        for actor, hp in zip(
            roster, [health] + [pack.support_hp] * (len(roster) - 1), strict=True
        ):
            attacks.append(
                {
                    "scene_class": room.class_id,
                    "server_id": actor.server_id,
                    "hp": hp,
                    "experience": 0,
                    "shared_respawn_ms": (pack.duration_seconds + 60) * 1000,
                }
            )
        goal = goals[key]
        if (
            goal.kind
            != {
                "fight": "combat_encounter",
                "rescue": "assist_group",
                "clear": "defeat",
            }[spec.kind]
        ):
            raise ValueError(
                f"The current payout policy no longer identifies the objective of {key}"
            )
        mission = dict(
            mission_id=key,
            scene_class=pack.base_scene,
            prerequisite_id={"json_null": True},
            npc=board,
            turn_in_npc=board,
            repeat_daily=True,
            can_abandon=spec.kind == "clear",
            access={"min_level": pack.activity_level},
            **balance.payouts[goal.pay].model_dump(exclude_none=True),
            action={
                "guild_commission": {
                    "kind": spec.kind,
                    "scene_class": room.class_id,
                    "entry_scene": origin.class_id,
                    "entry_npc": contact(gate, pack.contact_radius),
                    "spawn": list(spawn),
                    "targets": [actor.server_id for actor in roster],
                    "duration_seconds": pack.duration_seconds,
                    "daily_quota": 1 if spec.kind == "clear" else pack.daily_quota,
                }
            },
        )
        if finish is not None:
            mission["action"]["guild_commission"].update(
                rescue_actor_id=finish.server_id, rescue_radius=pack.rescue_radius
            )
        missions.append(mission)
    return missions, attacks, actors


def make_actor(key, model, point, attributes, slots, *, enemy):
    """Reserve a distinct actor with the numeric catalog's actual affiliation.

    Args:
        key: Server-side instance-independent actor serial.
        model: Client data ID referenced by this role.
        point: Confirmed location for the actor.
        attributes: Mounted numeric NPC rows.
        slots: Reserved keys, amended after a successful reservation.
        enemy: Whether this actor must have hostile combat properties.

    Returns:
        An actor supported by the selected numeric NPC row.

    Raises:
        ValueError: The ID is already in use or the affiliation differs.
    """
    row = attributes[model]
    force, combat = (int(row[name]) for name in ("ForceId", "CombatNPC"))
    if key in slots or not (
        force in (2, 3) and combat == 1 if enemy else force == 1 and combat == 0
    ):
        raise ValueError(
            f"Actor {key} cannot mount model {model} in this commission role"
        )
    actor = SceneNpc(key, model, point, int(row["Level"]), force)
    slots.add(key)
    return actor


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, combat_output):
    """Publish a validated commission pack as fresh relocatable launch layers.

    Args:
        configs: Launch layers, starting with their editable map owner.
        policy: Operator TOML beside the shared quest balance policy.
        apk: Local numeric reference package.
        schema: Matching local numeric field layout.
        output: New world profile path.
        combat_output: New combat profile path.

    Returns:
        Installed mission IDs and baseline-to-output counts.

    Raises:
        ValueError: Inputs, original routes or prepared profiles conflict.
        FileExistsError: A requested output already exists.
    """
    owner = configs[0]
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    if (
        combat_owner == owner
        or output == combat_output
        or {output, combat_output} & set(configs)
    ):
        raise ValueError(
            "Guild commissions require separate, fresh world and combat files"
        )
    for path in (output, combat_output):
        if path.exists():
            raise FileExistsError(path)
    pack = CommissionPack.model_validate(read_profile_document(policy))
    balance = BalancePlan.model_validate(
        read_profile_document(policy.with_name("quest-balance.toml"))
    )
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    installed = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    model, board_hint, encounters = read_encounters(root, apk, schema, pack)
    if {spec.mission_id for spec in encounters} & previous.keys():
        raise ValueError(
            "The world already provides one or more requested guild commissions"
        )
    world = relocate_document(owner, output.parent, arguments=launch)
    combat = relocate_document(combat_owner, combat_output.parent, arguments=launch)
    profiles = world["scenario"]["profiles"]
    add_scene_profiles(
        profiles,
        installed,
        root,
        dict.fromkeys(
            {entry.entry_scene for entry in encounters} - {pack.base_scene}, ()
        ),
    )
    scenes, additions = checked_scenes(root, pack, encounters, installed)
    attrs = localized_rows(
        root,
        "NpcAttr",
        {
            model,
            *pack.clear.supports,
            *(
                actor
                for spec in encounters
                for actor in (spec.entry_actor, spec.target_actor)
            ),
        },
        ("Level", "CombatNPC", "ForceId"),
        integers=True,
    )
    base = scenes[pack.base_scene]
    giver = make_actor(
        pack.actor_base,
        model,
        grounded_position(base, board_hint),
        attrs,
        set(),
        enemy=False,
    )
    if any(
        npc.server_id == giver.server_id
        for scene in installed.values()
        for npc in scene.npcs
    ):
        raise ValueError("Guild manager actor ID collides with the existing profile")
    with cache_route_searches():
        check_approach(base, giver.position, pack.contact_radius)
        missions, targets, actors = stage_encounters(
            pack, encounters, scenes, attrs, giver, balance
        )
    profiles["extra_scene"].extend(map(tomlkit.item, additions))
    append_scene_actors(world, actors)
    profiles["quest"].extend(map(tomlkit.item, missions))
    combat["scenario"]["profiles"]["combat"]["targets"].extend(
        map(tomlkit.item, targets)
    )
    with (
        staged_toml(output, world) as first,
        staged_toml(combat_output, combat) as second,
    ):
        mapped = {owner: first, combat_owner: second}
        _, primary, result = load_profile(
            [mapped.get(layer, layer) for layer in configs]
        )
        loaded = parse_missions(result["quest"])
        expected = {entry["mission_id"] for entry in missions}
        if loaded.keys() - previous.keys() != expected or any(
            loaded[key] != mission for key, mission in previous.items()
        ):
            raise ValueError(
                "Adding the guild commissions changed the existing mission set"
            )
        resolved_scenes = {
            scene.class_id: scene for scene in (primary, *result["extra_scenes"])
        }
        parse_combat(result["combat"], resolved_scenes, loaded)
        publish_profiles(((first, output), (second, combat_output)))
    return {
        "added": sorted(expected),
        "rooms": sorted(scenes.keys() - installed.keys()),
        "loaded": len(loaded),
    }


def main():
    """Install the selected policy from existing profiles and mounted resources."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World, combat, and support layers",
    )
    for option in ("pack", "apk", "schema", "output", "combat-output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                args.pack,
                args.apk,
                args.schema,
                args.output.resolve(),
                args.combat_output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
