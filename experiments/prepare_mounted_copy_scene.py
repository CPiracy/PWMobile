#!/usr/bin/env python3
"""Prepare an authored copy scene on the mounted catalog terrain."""

import argparse
import json
from pathlib import Path
from typing import Annotated

from pydantic import Field

from pwm.config.base import Model
from pwm.config.mission_catalog import localized_rows
from pwm.config.profile_fields import Distance, Id
from pwm.game.global_game import parse_scene
from pwm.game.navigation import PoleGrid


class ActorOffset(Model):
    """One authored scene actor relative to the mounted copy arrival."""

    server_id: Id
    data_id: Id
    offset: Annotated[list[int | float], Field(min_length=2, max_length=2)]


class Layout(Model):
    """Copy source and authored positions for its scene actors."""

    class_id: Id
    source_scene: Id
    move_speed: Distance
    actors: list[ActorOffset]
    environment_id: int | None = None
    spawn_height_fallback: Annotated[int | float, Field(ge=-1e7, le=1e7)] | None = None


def copy_scene_profile(root, layout):
    """Resolve a configured copy layout to the existing scene profile schema.

    Args:
        root: Mounted localized tables and terrain directory.
        layout: Authored copy class, source, move speed and actor offsets.

    Returns:
        A scene profile with the mounted arrival and grounded actors.

    Raises:
        ValueError: The copy source, terrain or actor layout is incompatible.
        OSError: A required local terrain file cannot be read.
    """
    layout = Layout.model_validate(layout)
    columns = ("Type", "SourceSceneClass", "CopySceneID", "ScenePolesInfo", "Entry_x", "Entry_y", "Entry_z")
    row = localized_rows(root, "SceneClass", {layout.class_id}, columns)[layout.class_id]
    if int(row["Type"]) != 2 or int(row["CopySceneID"]) <= 0 or int(row["SourceSceneClass"]) != layout.source_scene:
        raise ValueError(f"Scene {layout.class_id} does not describe the selected copy source")
    directory = (root / "SubResPackage/Map").resolve(strict=True)
    poles = (directory / Path(row["ScenePolesInfo"]).name).resolve(strict=True)
    if not poles.is_relative_to(directory) or poles.suffix.casefold() != ".poles" or not poles.is_file():
        raise ValueError(f"Invalid mounted terrain for scene {layout.class_id}")
    arrival = [float(row[f"Entry_{axis}"]) for axis in "xyz"]
    ground = PoleGrid(poles.read_bytes())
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
    if layout.environment_id is not None:
        profile["environment_id"] = layout.environment_id
    grids = {poles: ground}
    scene = parse_scene(profile, grids=grids)
    actors = (
        localized_rows(root, "NpcAttr", {actor.data_id for actor in layout.actors}, ("Level", "ForceId"))
        if layout.actors
        else {}
    )
    ids, positions = set(), set()
    npcs = []
    x, y, z = scene.spawn
    for actor in layout.actors:
        dx, dz = actor.offset
        point = scene.ground.resolve_entry((x + dx, y, z + dz))
        if actor.server_id in ids or point in positions or not scene.accepts_move(scene.spawn, point):
            raise ValueError(f"Duplicate or unreachable copy actor {actor.server_id}")
        ids.add(actor.server_id)
        positions.add(point)
        attrs = actors[actor.data_id]
        npcs.append(
            dict(
                server_id=actor.server_id,
                data_id=actor.data_id,
                position=list(point),
                level=int(attrs["Level"]),
                force=int(attrs["ForceId"]),
            )
        )
    profile["npcs"] = npcs
    parse_scene(profile, grids=grids)
    return profile


def main(argv=None):
    """Write a validated runtime scene profile outside the mounted resource tree.

    Args:
        argv: Optional local command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdn-root", type=Path, required=True, help="Root of local scene and NPC tables")
    parser.add_argument("--layout", type=Path, required=True, help="JSON file with authored relative actor positions")
    parser.add_argument("--output", type=Path, required=True, help="Generated scene profile path")
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        if output == args.layout.resolve():
            raise ValueError("Use a separate output file")
        if output.is_relative_to(args.cdn_root.resolve()):
            raise ValueError("Write generated scene profiles outside the mounted resource tree")
        profile = copy_scene_profile(args.cdn_root, json.loads(args.layout.read_text(encoding="utf-8")))
        args.output.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
