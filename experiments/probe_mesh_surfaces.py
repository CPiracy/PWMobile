#!/usr/bin/env python3
"""Intersect original Unity scene meshes with vertical probes at map coordinates."""

import argparse
import json
from pathlib import Path
import re

import UnityPy
from UnityPy.helpers.MeshHelper import MeshHandler


def transform_chain(game_object):
    components = (entry.component for entry in game_object.m_Component)
    transform = next(pointer for pointer in components if pointer.type.name == 'Transform')
    while transform:
        item = transform.read()
        yield item.m_LocalPosition, item.m_LocalRotation, item.m_LocalScale
        transform = item.m_Father


def world_position(vertex, transforms):
    x, y, z = vertex[:3]
    for translation, rotation, scale in transforms:
        x, y, z = x * scale.x, y * scale.y, z * scale.z
        tx = 2 * (rotation.y * z - rotation.z * y)
        ty = 2 * (rotation.z * x - rotation.x * z)
        tz = 2 * (rotation.x * y - rotation.y * x)
        x, y, z = (x + rotation.w * tx + rotation.y * tz - rotation.z * ty + translation.x,
                   y + rotation.w * ty + rotation.z * tx - rotation.x * tz + translation.y,
                   z + rotation.w * tz + rotation.x * ty - rotation.y * tx + translation.z)
    return x, y, z


def vertical_hit(x, z, a, b, c):
    abx, abz = b[0] - a[0], b[2] - a[2]
    acx, acz = c[0] - a[0], c[2] - a[2]
    determinant = abx * acz - acx * abz
    if abs(determinant) < 1e-8:
        return None
    dx, dz = x - a[0], z - a[2]
    u = (dx * acz - acx * dz) / determinant
    v = (abx * dz - dx * abz) / determinant
    if u >= -1e-7 and v >= -1e-7 and u + v <= 1 + 1e-7:
        return a[1] + u * (b[1] - a[1]) + v * (c[1] - a[1])
    return None


def intersections(bundle, scene, kind, object_match, coordinates, dependencies=(), object_id=None):
    archive = UnityPy.load(bundle.read_bytes())
    for path in dependencies:
        archive.load_file(str(path))
    records = []
    for reader in archive.objects:
        if reader.type.name != kind or reader.assets_file.name != scene:
            continue
        component = reader.read()
        if not component.m_Mesh or not getattr(component, 'm_Enabled', True):
            continue
        if object_id is not None and component.m_GameObject.m_PathID != object_id:
            continue
        game_object = component.m_GameObject.read()
        if not object_match.search(game_object.m_Name):
            continue
        source = component.m_Mesh.deref()
        handler = MeshHandler(source.read())
        handler.process()
        transforms = tuple(transform_chain(game_object))
        submeshes = handler.get_triangles()
        first, count = 0, len(submeshes)
        if kind == 'MeshFilter':
            renderer = next((entry.component.read() for entry in game_object.m_Component
                             if entry.component and entry.component.type.name == 'MeshRenderer'), None)
            batch = getattr(renderer, 'm_StaticBatchInfo', None)
            if batch and batch.subMeshCount:
                first, count = batch.firstSubMesh, batch.subMeshCount
                root = renderer.m_StaticBatchRoot
                transforms = tuple(transform_chain(root.read().m_GameObject.read())) if root else ()
        faces = [face for submesh in submeshes[first:first + count] for face in submesh]
        indices = {index for face in faces for index in face}
        vertices = {index: world_position(handler.m_Vertices[index], transforms) for index in indices}
        if not vertices:
            continue
        bounds = [[round(bound(vertex[axis] for vertex in vertices.values()), 6) for axis in range(3)]
                  for bound in (min, max)]
        for x, z in coordinates:
            heights = {round(height, 6) for i, j, k in faces
                       if (height := vertical_hit(x, z, vertices[i], vertices[j], vertices[k])) is not None}
            if heights:
                records.append({'xz': [x, z], 'heights': sorted(heights), 'object': game_object.m_Name,
                                'component_id': reader.path_id, 'serialized_file': source.assets_file.name,
                                'mesh_id': source.path_id, 'mesh': handler.src.m_Name,
                                'object_id': component.m_GameObject.m_PathID, 'bounds': bounds,
                                'submesh_range': [first, count]})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('--scene', required=True, help='serialized scene name inside the bundle')
    parser.add_argument('--component', choices=('MeshCollider', 'MeshFilter'), default='MeshCollider')
    parser.add_argument('--object', type=re.compile, default=re.compile(''), help='GameObject name pattern')
    parser.add_argument('--object-id', type=int, help='GameObject PathID in the selected serialized scene')
    parser.add_argument('--xz', type=float, nargs=2, action='append', required=True)
    parser.add_argument('--dependency', type=Path, action='append', default=[])
    args = parser.parse_args()
    result = intersections(args.bundle, args.scene, args.component, args.object, args.xz, args.dependency, args.object_id)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
