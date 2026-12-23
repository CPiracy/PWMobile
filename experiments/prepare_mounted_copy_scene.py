#!/usr/bin/env python3
"""Prepare an authored copy scene on the mounted catalog terrain."""

import argparse
import json
from pathlib import Path
from typing import Annotated, Literal

import tomlkit
from pydantic import Field, TypeAdapter

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    localized_rows,
    private_arrival_point,
    private_departure_point,
)
from pwm.config.mission_destinations import mounted_ground, validate_portal_arrival
from pwm.config.profile_fields import Distance, Id, Point
from pwm.config.scenes import Portal
from pwm.game.global_game import parse_scene


class ActorOffset(Model):
    """One authored scene actor relative to the mounted copy arrival."""

    server_id: Id
    data_id: Id
    offset: Annotated[list[int | float], Field(min_length=2, max_length=2)]


class MissionActor(Model):
    """One actor positioned at the mounted target of a selected mission."""

    server_id: Id
    target_mission_id: Id


class Layout(Model):
    """Copy source and authored positions for its scene actors."""

    class_id: Id
    source_scene: Id
    move_speed: Distance
    actors: list[ActorOffset | MissionActor]
    allow_pole_swim: bool = False
    environment_id: int | None = None
    story_entry: Point | None = None
    spawn_height_fallback: Annotated[int | float, Field(ge=-1e7, le=1e7)] | None = None


class ArrivalLayout(Model):
    """Private journey destination with one public exit."""

    class_id: Id
    exit_to: Id
    move_speed: Distance
    arrival_only: Literal[True]
    return_to_source: bool = False
    entry_mission_id: Id | None = None
    portal_entry_mission_id: Id | None = None
    mission_portal: list[Portal] = Field(default_factory=list)


def copy_scene_profile(root, layout):
    """Resolve a configured copy layout to the existing scene profile schema.

    Args:
        root: Mounted localized tables and terrain directory.
        layout: Authored copy class, source, move speed and actor placements or a shared arrival map.

    Returns:
        A scene profile with a validated story or catalog arrival and grounded actors.

    Raises:
        ValueError: The copy source, terrain or actor layout is incompatible.
        OSError: A required local terrain file cannot be read.
    """
    layout = TypeAdapter(Layout | ArrivalLayout).validate_python(layout)
    is_arrival = isinstance(layout, ArrivalLayout)
    if is_arrival:
        expected_source = layout.exit_to if layout.return_to_source else -1
    else:
        expected_source = layout.source_scene
    columns = ("Type", "SourceSceneClass", "CopySceneID", "ScenePolesInfo", "Entry_x", "Entry_y", "Entry_z")
    row = localized_rows(root, "SceneClass", {layout.class_id}, columns)[layout.class_id]
    if int(row["Type"]) != 2 or int(row["CopySceneID"]) <= 0 or int(row["SourceSceneClass"]) != expected_source:
        raise ValueError(f"Scene {layout.class_id} does not describe the selected copy source")
    poles, ground = mounted_ground(root, row, layout.class_id)
    entry = [float(row[f"Entry_{axis}"]) for axis in "xyz"]
    if is_arrival:
        if layout.portal_entry_mission_id is not None:
            if layout.return_to_source or layout.entry_mission_id is not None or layout.mission_portal:
                raise ValueError("A portal arrival requires a bare shared private destination")
            validate_portal_arrival(root, layout.portal_entry_mission_id, layout.exit_to, layout.class_id)
            if not ground.on_surface(entry):
                raise ValueError(f"Unsupported mounted portal arrival for scene {layout.class_id}")
            ground.resolve_entry(entry)
        elif layout.entry_mission_id is not None:
            if not layout.return_to_source:
                raise ValueError("A survey entry requires the copy's public source")
            entry = list(
                private_departure_point(root, layout.entry_mission_id, layout.exit_to, layout.class_id, ground)
            )
        elif layout.return_to_source:
            entry = list(private_arrival_point(ground, entry, layout.class_id))
        profile = dict(
            class_id=layout.class_id,
            exit_to=layout.exit_to,
            spawn=entry,
            ground_poles=str(poles),
            require_ground_contact=True,
            move_speed=layout.move_speed,
            arrival_only=True,
        )
        if layout.entry_mission_id is not None:
            profile["safe_point_fallback"] = entry
        if layout.mission_portal:
            profile["mission_portal"] = [portal.model_dump(exclude_none=True) for portal in layout.mission_portal]
        scene = parse_scene(profile, grids={poles: ground})
        if not scene.accepts_entry_position(entry, scene.ground_profile):
            raise ValueError(f"Unreachable mounted arrival for scene {layout.class_id}")
        return profile
    if layout.story_entry is not None and layout.spawn_height_fallback is not None:
        raise ValueError("A story entry cannot use the generic entry height fallback")
    arrival = layout.story_entry or entry
    try:
        ground.resolve_entry(arrival)
    except ValueError:
        heights = set(ground.surfaces_at(arrival[0], arrival[2]))
        if layout.spawn_height_fallback is None or heights != {layout.spawn_height_fallback}:
            raise
        arrival[1] = layout.spawn_height_fallback
        ground.resolve_entry(arrival)
    profile = dict(
        class_id=layout.class_id,
        exit_to=layout.source_scene,
        spawn=arrival,
        ground_poles=str(poles),
        derive_spawn_height=True,
        require_ground_contact=True,
        move_speed=layout.move_speed,
    )
    if layout.allow_pole_swim:
        profile["allow_pole_swim"] = True
    if layout.environment_id is not None:
        profile["environment_id"] = layout.environment_id
    grids = {poles: ground}
    scene = parse_scene(profile, grids=grids)
    if layout.story_entry is not None:
        profile["safe_point_fallback"] = list(scene.spawn)
    mission_ids = {actor.target_mission_id for actor in layout.actors if isinstance(actor, MissionActor)}
    targets = (
        localized_rows(
            root, "MisDictionary", mission_ids, ("TarNpcSceneID0", "TarNpcDataID0", "TarPosX0", "TarPosY0", "TarPosZ0")
        )
        if mission_ids
        else {}
    )
    ids, positions = set(), set()
    placed = []
    x, y, z = scene.spawn
    for actor in layout.actors:
        if isinstance(actor, MissionActor):
            target = targets[actor.target_mission_id]
            data_id = int(target["TarNpcDataID0"])
            if int(target["TarNpcSceneID0"]) != layout.class_id or data_id <= 0:
                raise ValueError(f"Mission {actor.target_mission_id} has no matching copy target")
            point = scene.ground.resolve_entry(tuple(float(target[f"TarPos{axis}0"]) for axis in "XYZ"))
        else:
            data_id = actor.data_id
            dx, dz = actor.offset
            point = scene.ground.resolve_entry((x + dx, y, z + dz))
            if not scene.accepts_move(scene.spawn, point):
                raise ValueError(f"Unreachable copy actor {actor.server_id}")
        if actor.server_id in ids or point in positions:
            raise ValueError(f"Duplicate copy actor {actor.server_id}")
        ids.add(actor.server_id)
        positions.add(point)
        placed.append((actor.server_id, data_id, point))
    attrs = (
        localized_rows(root, "NpcAttr", {data_id for _, data_id, _ in placed}, ("Level", "ForceId")) if placed else {}
    )
    profile["npcs"] = [
        dict(
            server_id=server_id,
            data_id=data_id,
            position=list(point),
            level=int(attrs[data_id]["Level"]),
            force=int(attrs[data_id]["ForceId"]),
        )
        for server_id, data_id, point in placed
    ]
    parse_scene(profile, grids=grids)
    return profile


def main(argv=None):
    """Write a validated runtime scene profile outside the mounted resource tree.

    Args:
        argv: Optional local command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdn-root", type=Path, required=True, help="Root of local scene and NPC tables")
    parser.add_argument(
        "--layout", type=Path, required=True, help="TOML or JSON file with authored relative actor positions"
    )
    parser.add_argument("--output", type=Path, required=True, help="Output .toml scene list fragment or .json scene")
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        if output == args.layout.resolve():
            raise ValueError("Use a separate output file")
        if output.is_relative_to(args.cdn_root.resolve()):
            raise ValueError("Write generated scene profiles outside the mounted resource tree")
        profile = copy_scene_profile(args.cdn_root, read_profile_document(args.layout))
        if output.suffix.lower() == ".toml":
            content = tomlkit.dumps({"scenario": {"profiles": {"extra_scene": [profile]}}})
        else:
            content = json.dumps(profile, indent=2) + "\n"
        args.output.write_text(content, encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
