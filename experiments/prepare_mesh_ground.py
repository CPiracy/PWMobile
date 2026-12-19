#!/usr/bin/env python3
"""Export world-space triangles from explicitly selected local Unity mesh colliders."""

import argparse
import json
import math
from pathlib import Path

import UnityPy
from probe_mesh_surfaces import transform_chain, world_position
from UnityPy.helpers.MeshHelper import MeshHandler


def collider_triangles(component):
    """Transform every triangle from an enabled collider into world coordinates.

    Args:
        component: Decoded Unity MeshCollider with a mesh and transform hierarchy.

    Returns:
        Oriented triples of finite world-space XYZ vertices.

    Raises:
        ValueError: The selected collider is disabled, empty or has nonfinite coordinates.
    """
    if not getattr(component, "m_Enabled", True) or not component.m_Mesh:
        raise ValueError("Selected mesh collider is disabled or has no mesh")
    handler = MeshHandler(component.m_Mesh.deref().read())
    handler.process()
    transforms = tuple(transform_chain(component.m_GameObject.read()))
    faces = [face for submesh in handler.get_triangles() for face in submesh]
    if not faces:
        raise ValueError("Selected mesh collider has no triangles")
    vertices = {
        index: tuple(map(float, world_position(handler.m_Vertices[index], transforms)))
        for index in {index for face in faces for index in face}
    }
    if not all(math.isfinite(value) for vertex in vertices.values() for value in vertex):
        raise ValueError("Selected mesh collider has nonfinite vertices")
    return [tuple(vertices[index] for index in face) for face in faces]


def mesh_profile(archive, scene, collider_ids, scene_class):
    """Collect full geometry for an explicit, unambiguous collider selection.

    Args:
        archive: Loaded Unity bundle and dependencies.
        scene: Exact serialized scene filename.
        collider_ids: Requested MeshCollider component PathIDs in that scene.
        scene_class: Server scene class to which the local geometry belongs.

    Returns:
        A JSON-compatible object with the scene class and oriented world triangles.

    Raises:
        ValueError: A selection is missing, ambiguous or does not yield geometry.
    """
    requested = set(collider_ids)
    if not requested or scene_class <= 0:
        raise ValueError("Expected a positive scene class and at least one collider ID")
    selected = {}
    for reader in archive.objects:
        if reader.assets_file.name != scene or reader.type.name != "MeshCollider" or reader.path_id not in requested:
            continue
        if reader.path_id in selected:
            raise ValueError(f"Ambiguous MeshCollider PathID {reader.path_id} in scene {scene}")
        selected[reader.path_id] = reader
    missing = requested - selected.keys()
    if missing:
        raise ValueError(f"Missing MeshCollider PathIDs {sorted(missing)} in scene {scene}")
    triangles = [face for path_id in sorted(requested) for face in collider_triangles(selected[path_id].read())]
    return {"scene_class": scene_class, "triangles": triangles}


def write_profile(output, profile):
    """Write a compact local JSON mesh profile.

    Args:
        output: New destination outside the repository.
        profile: Scene-bound geometry to write.
    """
    with output.open("x", encoding="utf-8") as stream:
        json.dump(profile, stream, separators=(",", ":"), allow_nan=False)
        stream.write("\n")


def main():
    """Export selected colliders from a local bundle using the command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--scene", required=True, help="exact serialized scene filename inside the bundle")
    parser.add_argument("--scene-class", required=True, type=int, help="scene class for the local server profile")
    parser.add_argument("--collider-id", required=True, type=int, action="append", help="MeshCollider component PathID")
    parser.add_argument("--dependency", type=Path, action="append", default=[])
    parser.add_argument("--output", type=Path, required=True, help="new local JSON profile outside the repository")
    args = parser.parse_args()
    archive = UnityPy.load(args.bundle.read_bytes())
    for dependency in args.dependency:
        archive.load_file(str(dependency))
    profile = mesh_profile(archive, args.scene, args.collider_id, args.scene_class)
    write_profile(args.output, profile)
    print(f"Exported {len(profile['triangles'])} triangles to {args.output}")


if __name__ == "__main__":
    main()
