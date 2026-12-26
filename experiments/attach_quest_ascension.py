"""Attach four ascension boundaries, their original level series and authored training."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import tomlkit
from acceptance_navigation import cache_route_searches, route_to
from attach_quest_attuned import native_bonus
from attach_quest_defeats import COMBAT_OWNER, append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_middle_reports import ReportContact, public_destinations, resolve_contact
from attach_quest_progression_levels import (
    ProgressionPack,
    TrainingCamp,
    grounded_position,
    place_camps,
    publish_profiles,
    training_budget,
)
from attach_quest_veteran_reports import selected_reward_catalog
from audit_mission_limits import load_tables
from prepare_catalog_progression import extend_catalog_progression
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, read_mission_links
from pwm.config.mission_levels import (
    LEVEL_PATTERNS,
    parse_level_threshold,
    raw_level,
    read_level_offsets,
    read_level_text,
)
from pwm.config.profile_fields import Distance, Id, Point
from pwm.game.global_combat import parse_combat
from pwm.game.global_missions import MissionArea, parse_missions
from pydantic import Field


class AscendedPhase(Model):
    """One explicit transition and the ordered ordinary reports beyond it."""

    stage: Id
    boundary: Id
    gate_mission: Id
    milestones: Annotated[list[Id], Field(min_length=1)]


class Checkpoint(Model):
    """A local conversation or grounded inspection at a checked progression boundary."""

    mission_id: Id
    predecessor: Id
    source_predecessor: Id | None = None
    minimum_level: Id
    contact: ReportContact
    position: Point | None = None
    radius: Distance | None = None
    completed: list[Id] = Field(default_factory=list)


class ReadinessReport(Model):
    """A contact-free pause between existing chapters."""

    mission_id: Id
    predecessor: Id
    successor: Id
    boundary: Id


class AscensionPack(Model):
    """Stage milestones, author checkpoints, and experience sources through the last raw level."""

    ordinary_report: Id
    maximum_level: Id
    respawn_ms: Id
    mentor: ReportContact
    phases: Annotated[list[AscendedPhase], Field(min_length=4, max_length=4)]
    checkpoints: Annotated[list[Checkpoint], Field(min_length=1)]
    camps: Annotated[list[TrainingCamp], Field(min_length=1)]
    readiness: list[ReadinessReport] = Field(default_factory=list)


def insert_readiness(rows, spec, links, gates):
    """Insert a pending ascension report between verified source contacts.

    Args:
        rows: Mutable ordered list of ordinary mission configurations.
        spec: Author-selected wait, boundary and adjacent mission IDs.
        links: Mounted catalog relationships for the active version.
        gates: Level-to-mission mapping for the installed progression profile.

    Raises:
        ValueError: A source, admission or existing automatic handoff disagrees.
    """
    index = {row["mission_id"]: i for i, row in enumerate(rows)}
    before, key, after = spec.predecessor, spec.mission_id, spec.successor
    if (
        len(index) != len(rows)
        or key in index
        or before not in index
        or after not in index
        or index[before] >= index[after]
        or str(spec.boundary) not in gates
        or links.get(before) != (False, {"NextMisID0": key}, (2, 3))
        or links.get(key) != (False, {"NextMisID0": after}, (2, 3))
    ):
        raise ValueError(f"Unverified ascension readiness route {before} through {key} to {after}")
    parent, target = rows[index[before]], rows[index[after]]
    if (
        "auto_accept_next" in parent
        or parent["scene_class"] != target["scene_class"]
        or target.get("prerequisite_id") != before
        or target["action"] != {"speak": True}
        or "legacy_predecessor_id" in target
    ):
        raise ValueError(f"Cannot replace the existing admission to {after}")
    report = {
        "mission_id": key,
        "scene_class": parent["scene_class"],
        "npc": None,
        "prerequisite_id": before,
        "excluded_missions": [after],
        "action": {"ready_for_ascension": spec.boundary},
        "personal_level_report": True,
    }
    parent["auto_accept_next"] = key
    target["legacy_predecessor_id"] = before
    target["prerequisite_id"] = key
    rows.insert(index[after], tomlkit.item(toml_values(report)) if isinstance(rows, tomlkit.items.AoT) else report)


@cache_catalog_reads()
def attach_readiness(configs, pack, apk, schema, output):
    """Attach readiness to an existing progression curve.

    Args:
        configs: World document followed by all supporting profile layers.
        pack: Reviewed ascension policy including the local readiness conditions.
        apk: Local numeric table source for the installed mobile version.
        schema: Schema used to read the numeric tables.
        output: New world file in the source directory.

    Returns:
        IDs of the inserted reports and the number of loaded ordinary missions.

    Raises:
        ValueError: A gate, table reference or unchanged mission fails verification.
        OSError: An input is unreadable or the new file cannot be created.
    """
    if not pack.readiness or output.parent != configs[0].parent or output.exists():
        raise ValueError("Readiness requires a nonempty policy and an unused sibling output")
    launch, _, options = load_profile(configs)
    gates = options["progression"]["automatic"]["ascension_gates"]
    if gates != {str(phase.boundary): phase.gate_mission for phase in pack.phases}:
        raise ValueError("Readiness requires all configured ascension gates")
    previous = parse_missions(options["quest"])
    links = read_mission_links(Path(launch["game_profession_cdn_root"]))
    tables = {
        name: rows
        for name, (rows, _) in load_tables(
            apk, schema.read_text(encoding="utf-8-sig"), ("MisBase", "MisLimit", "MisBonus")
        ).items()
    }
    document = tomlkit.parse(configs[0].read_text(encoding="utf-8-sig"))
    rows = document["scenario"]["profiles"]["quest"]
    changed = set()
    added = set()
    for spec in pack.readiness:
        for key, predecessor in ((spec.mission_id, spec.predecessor), (spec.successor, spec.mission_id)):
            limit = tables["MisLimit"][tables["MisBase"][key]["m_LimitID"]]
            if (
                limit["m_LowLevel"] != spec.boundary
                or [p for p in limit["m_PreMisIDOr"] if p > 0] != [predecessor]
                or any(p > 0 for name in ("m_PreMisIDAnd", "m_PreMisIDNot") for p in limit[name])
            ):
                raise ValueError(f"Unverified admission at ascension step {key}")
        if native_bonus(spec.mission_id, tables, award_experience=True):
            raise ValueError("A readiness pause cannot silently discard a source reward")
        insert_readiness(rows, spec, links, gates)
        changed.update((spec.predecessor, spec.successor))
        added.add(spec.mission_id)
    with staged_toml(configs[0], document) as path:
        _, _, resolved = load_profile([path, *configs[1:]])
        after = parse_missions(resolved["quest"])
        if after.keys() != previous.keys() | added or any(after[i] != previous[i] for i in previous.keys() - changed):
            raise ValueError("Readiness changed an unrelated mission")
        publish_profiles(((path, output),))
    return {"readiness": sorted(added), "missions": len(after)}


def build_milestones(existing, ids, thresholds, scene_id, mentor, rewards):
    """Keep ordered receipts and use a handoff contact at an inter-map boundary."""
    previous = existing[-1]
    rows = []
    for key in ids:
        personal = previous["scene_class"] == scene_id
        if personal:
            previous["auto_accept_next"] = key
        row = {
            "mission_id": key,
            "scene_class": scene_id,
            "npc": None if personal else mentor,
            "prerequisite_id": previous["mission_id"],
            "action": {"reach_level": thresholds[key]},
            **rewards[key],
        }
        if personal:
            row["personal_level_report"] = True
        rows.append(row)
        previous = row
    return rows


def verify_sources(pack, root, tables):
    """Read both locale thresholds and confirm the exact native ordered phase links."""
    offsets = read_level_offsets(root)
    links = read_mission_links(root)
    selected = {key for phase in pack.phases for key in phase.milestones}
    if len(selected) != sum(len(phase.milestones) for phase in pack.phases):
        raise ValueError("An ascended report must belong to exactly one phase")
    text = {locale: read_level_text(root, locale, selected) for locale in LEVEL_PATTERNS}
    bases, limits, goals = (tables[key] for key in ("MisBase", "MisLimit", "MisLevelUp"))
    thresholds = {}
    for stage, phase in enumerate(pack.phases, 1):
        if phase.stage != stage or offsets.get(stage) != phase.boundary:
            raise ValueError(f"Unknown ascension boundary {phase.boundary} for stage {phase.stage}")
        parent, previous_level = phase.gate_mission, phase.boundary
        for key in phase.milestones:
            goal = bases[key]
            limit = limits[goal["m_LimitID"]]
            localized = [parse_level_threshold(locale, lookup[key]) for locale, lookup in text.items()]
            if (
                links[key][0]
                or links[key][2] != (2, 8)
                or links[parent][1].get("NextMisID0") != key
                or parent not in limit["m_PreMisIDOr"]
                or any(value > 0 for name in ("m_PreMisIDAnd", "m_PreMisIDNot") for value in limit[name])
                or any(limit[field] > 0 for field in ("m_ProfessionID", "m_RaceID", "m_LowXiuZhenLevel"))
                or limit["m_Camp"] >= 0
                or goals[goal["m_LogicID"][0]]["m_MisTraceType"] != 1
                or localized[0] is None
                or any(level != localized[0] for level in localized)
                or localized[0][0] != stage
            ):
                raise ValueError(f"Unverified level objective {key} after {parent}")
            level = raw_level(*localized[0])
            if not previous_level < level <= pack.maximum_level:
                raise ValueError(f"Invalid order or ceiling at ascended objective {key}")
            thresholds[key] = level
            parent, previous_level = key, level
    for phase, following in zip(pack.phases, pack.phases[1:]):
        if thresholds[phase.milestones[-1]] != following.boundary:
            raise ValueError("Each stage must terminate at the next native boundary")
    if max(thresholds.values()) != pack.maximum_level:
        raise ValueError("The final objective and experience curve must have the same ceiling")
    for checkpoint in pack.checkpoints:
        base = bases[checkpoint.mission_id]
        limit = limits[base["m_LimitID"]]
        native_parent = checkpoint.source_predecessor or checkpoint.predecessor
        if limit["m_LowLevel"] != checkpoint.minimum_level:
            raise ValueError(f"Unexpected source floor for checkpoint {checkpoint.mission_id}")
        if (
            links[native_parent][1].get("NextMisID0") != checkpoint.mission_id
            or native_parent not in limit["m_PreMisIDOr"]
        ):
            raise ValueError(f"Native bridge predecessor changed for {checkpoint.mission_id}")
    return thresholds


def build_checkpoints(pack, scenes, previous, tables, actors):
    """Mount the public chapter bridges with independent level and physical proof."""
    rows = {}
    for spec in pack.checkpoints:
        base = spec.mission_id
        if bool(spec.position) != bool(spec.radius) or set(spec.completed) - previous.keys():
            raise ValueError(f"Checkpoint {base} needs a supported position and verified local history")
        scene = scenes[spec.contact.scene_class]
        mentor = resolve_contact(spec.contact, scenes, tables, actors)
        action = {"speak": True}
        if spec.position:
            point = grounded_position(scene, spec.position)
            route_to(
                scene, tuple(mentor["position"]), MissionArea(point, spec.radius), require_step=True, dry_only=True
            )
            action = {"position": list(point), "radius": spec.radius, "requires_interaction": True}
        rows[base] = {
            "mission_id": base,
            "scene_class": scene.class_id,
            "prerequisite_id": spec.predecessor,
            "npc": mentor,
            "action": action,
            "access": {"min_level": spec.minimum_level, "all_of": spec.completed},
            **native_bonus(base, tables, award_experience=True),
        }
    return rows


def assemble_quests(pack, scenes, previous, tables, thresholds):
    """Connect all reports to a real boundary in their original stage order."""
    if pack.ordinary_report not in previous or previous[pack.ordinary_report].reach_level != pack.phases[0].boundary:
        raise ValueError("An ordinary end-of-level report must be mounted before ascension")
    actors = defaultdict(list)
    mentor = resolve_contact(pack.mentor, scenes, tables, actors)
    checkpoints = build_checkpoints(pack, scenes, previous, tables, actors)
    rewards = {key: native_bonus(key, tables, award_experience=True) for key in thresholds}
    rows = []
    ending_mission = pack.ordinary_report
    for phase in pack.phases:
        while phase.gate_mission in checkpoints:
            available = [key for key, row in checkpoints.items() if row["prerequisite_id"] == ending_mission]
            if len(available) != 1:
                raise ValueError(f"Unresolved progress toward ascension {phase.gate_mission}")
            (ending_mission,) = available
            rows.append(checkpoints.pop(ending_mission))
        if ending_mission != phase.gate_mission:
            raise ValueError(f"The last result must prove gate {phase.gate_mission}")
        rows.extend(build_milestones(rows, phase.milestones, thresholds, pack.mentor.scene_class, mentor, rewards))
        ending_mission = phase.milestones[-1]
    if checkpoints or previous.keys() & {row["mission_id"] for row in rows}:
        raise ValueError("The ascension sequence overlaps existing or unreachable objectives")
    return rows, actors


@cache_catalog_reads()
def attach(configs, pack, apk, schema, world_output, combat_output, bag_output):
    """Publish a validated local world, combat layer and reward selection together."""
    owner = configs[0]
    combat_owner = ConfigFiles.load(configs).owners[COMBAT_OWNER]
    outputs = ((owner, world_output), (combat_owner, combat_output))
    if len({world_output, combat_output, bag_output}) != 3 or any(
        output in configs or output.parent != source.parent or output.exists() for source, output in outputs
    ):
        raise ValueError("Ascension output needs three distinct unused sibling profiles")
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    previous = parse_missions(options["quest"])
    current = options["progression"]["automatic"]["max_auto_level"]
    if current != pack.phases[0].boundary:
        raise ValueError("The initial curve must end at the first ascension boundary")
    map_ids = {pack.mentor.scene_class, *(item.scene_class for item in pack.camps)}
    map_ids.update(checkpoint.contact.scene_class for checkpoint in pack.checkpoints)
    if map_ids - public_destinations(scenes, pack.mentor.scene_class) or any(
        pack.mentor.scene_class not in public_destinations(scenes, key) for key in map_ids
    ):
        raise ValueError("Every training and checkpoint map needs an existing public return route")
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("LevelUp", "MisBase", "MisBonus", "MisLimit", "MisLevelUp", "NpcAttr", "SceneNpc"),
        ).items()
    }
    thresholds = verify_sources(pack, root, tables)
    training = ProgressionPack(maximum_level=pack.maximum_level, respawn_ms=pack.respawn_ms, camps=pack.camps)
    budgets = training_budget(training, tables["LevelUp"], current)
    progression = extend_catalog_progression(options["progression"], tables["LevelUp"], pack.maximum_level)
    progression["automatic"]["ascension_gates"] = {str(phase.boundary): phase.gate_mission for phase in pack.phases}
    used = {mission.loot.npc_data_id for mission in previous.values() if mission.loot is not None}
    used.update(
        mission.item_operation.source_id
        for mission in previous.values()
        if mission.item_operation is not None and mission.item_operation.kind == "pickup"
    )
    with cache_route_searches():
        rows, contacts = assemble_quests(pack, scenes, previous, tables, thresholds)
        for scene_id, followers in contacts.items():
            if followers:
                scene = scenes[scene_id]
                scenes[scene_id] = replace(scene, npcs=(*scene.npcs, *followers))
        actors, targets = place_camps(training, scenes, root, used)
    for scene, contacts_in_scene in contacts.items():
        if contacts_in_scene:
            actors.setdefault(scene, []).extend(contacts_in_scene)
    items = {entry["item_id"] for row in rows for entry in row.get("items", ())}
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    combat["scenario"]["profiles"]["progression"] = progression
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    with selected_reward_catalog(configs, bag_output, items) as (bag_world, *extras):
        document = tomlkit.parse(bag_world.read_text(encoding="utf-8-sig"))
        append_scene_actors(document, actors)
        document["scenario"]["profiles"]["quest"].extend(tomlkit.item(toml_values(rows)))
        with staged_toml(owner, document) as map_path, staged_toml(combat_owner, combat) as combat_path:
            _, stage_primary, resolved = load_profile(
                [map_path, *(combat_path if path == combat_owner else path for path in extras)]
            )
            after = parse_missions(resolved["quest"])
            if set(after) != previous.keys() | {row["mission_id"] for row in rows} or any(
                after[key] != prior for key, prior in previous.items()
            ):
                raise ValueError("The ascension sequence changed an unrelated mission")
            stage_scenes = {scene.class_id: scene for scene in (stage_primary, *resolved["extra_scenes"])}
            parse_combat(resolved["combat"], stage_scenes, after)
            publish_profiles(((map_path, world_output), (combat_path, combat_output)))
    return {
        "cap": pack.maximum_level,
        "boundaries": progression["automatic"]["ascension_gates"],
        "level_reports": len(thresholds),
        "added": len(rows),
        "targets": len(targets),
        "solo_victories": budgets,
        "reward_items": sorted(items),
    }


def main(argv=None):
    """Attach a complete progression layer or update waits on a prepared curve.

    Args:
        argv: Optional arguments overriding the process command line.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True, help="World first, then launch support")
    for name in ("pack", "apk", "schema", "world-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--readiness-only", action="store_true", help="Insert the verified waits after curve assembly")
    parser.add_argument("--combat-output", type=Path)
    parser.add_argument("--bag-output", type=Path)
    args = parser.parse_args(argv)
    inputs = (
        [path.resolve() for path in args.config],
        AscensionPack.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.world_output.resolve(),
    )
    if args.readiness_only:
        if args.combat_output or args.bag_output:
            parser.error("--readiness-only publishes only the world document")
        result = attach_readiness(*inputs)
    else:
        if not args.combat_output or not args.bag_output:
            parser.error("Curve assembly also requires --combat-output and --bag-output")
        result = attach(*inputs, args.combat_output.resolve(), args.bag_output.resolve())
    print(json.dumps(result))


if __name__ == "__main__":
    main()
