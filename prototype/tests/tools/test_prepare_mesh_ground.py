import json
from types import SimpleNamespace

import prepare_mesh_ground as ground
import pytest


def reader(path_id, scene="local_scene", kind="MeshCollider", enabled=True, faces=None):
    """Build a synthetic collider reader with a transformed mesh and two submeshes."""
    vertices = ((0, 0, 0), (0, 0, 1), (1, 0, 1), (100, 2, 100), (100, 2, 101), (101, 2, 101))
    if faces is None:
        faces = (((0, 1, 2),), ((3, 4, 5),))
    mesh = SimpleNamespace(m_Vertices=vertices, get_triangles=lambda: faces, process=lambda: None)
    transform = SimpleNamespace(
        m_LocalPosition=SimpleNamespace(x=10, y=20, z=30),
        m_LocalRotation=SimpleNamespace(x=0, y=0, z=0, w=1),
        m_LocalScale=SimpleNamespace(x=2, y=1, z=3),
        m_Father=None,
    )
    pointer = SimpleNamespace(type=SimpleNamespace(name="Transform"), read=lambda: transform)
    game_object = SimpleNamespace(m_Component=(SimpleNamespace(component=pointer),))
    component = SimpleNamespace(
        m_Enabled=enabled,
        m_Mesh=SimpleNamespace(deref=lambda: SimpleNamespace(read=lambda: mesh)),
        m_GameObject=SimpleNamespace(read=lambda: game_object),
    )
    return SimpleNamespace(
        path_id=path_id,
        type=SimpleNamespace(name=kind),
        assets_file=SimpleNamespace(name=scene),
        read=lambda: component,
    )


def test_exports_all_faces_of_only_explicitly_selected_colliders(monkeypatch, tmp_path):
    """Keep every transformed face of the requested IDs and omit unrelated scene objects."""
    monkeypatch.setattr(ground, "MeshHandler", lambda mesh: mesh)
    archive = SimpleNamespace(
        objects=(reader(6), reader(7), reader(8), reader(7, scene="another"), reader(7, kind="MeshFilter"))
    )
    profile = ground.mesh_profile(archive, "local_scene", [7, 8], 91)
    output = tmp_path / "mesh.json"
    ground.write_profile(output, profile)
    near = [[10, 20, 30], [10, 20, 33], [12, 20, 33]]
    far = [[210, 22, 330], [210, 22, 333], [212, 22, 333]]
    assert json.loads(output.read_text()) == {"scene_class": 91, "triangles": [near, far, near, far]}


@pytest.mark.parametrize(
    "readers, requested",
    (
        ((reader(7, scene="another"),), [7]),
        ((reader(7, kind="MeshFilter"),), [7]),
        ((reader(7, enabled=False),), [7]),
        ((reader(7), reader(7)), [7]),
        ((reader(7, faces=()),), [7]),
        ((reader(7),), [7, 8]),
    ),
)
def test_incomplete_or_ambiguous_selection_cannot_export_partial_geometry(monkeypatch, readers, requested):
    """Fail if any requested collider is missing, disabled, empty or ambiguous."""
    monkeypatch.setattr(ground, "MeshHandler", lambda mesh: mesh)
    with pytest.raises(ValueError):
        ground.mesh_profile(SimpleNamespace(objects=readers), "local_scene", requested, 91)
