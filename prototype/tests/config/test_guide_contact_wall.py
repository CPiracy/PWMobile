"""Keep authored guide-contact height changes on the same permitted terrain."""

import struct

import pytest

from pwm.config.starter_missions import guide_contact
from pwm.game.global_game import Scene
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize("blocked", [False, True])
def test_guide_contact_uses_the_same_barrier_check_as_movement(blocked):
    """Reject a same-XZ guide height change when a physical ceiling separates it."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 0.5, 0.5, 4, 1, 1)
    grid = PoleGrid(header + struct.pack("<IBBHH", 0, 1, 0, 130, 0))
    floor = (
        ((0, 1.3, 0), (0, 1.3, 0.5), (0.5, 1.3, 0.5)),
        ((0, 1.3, 0), (0.5, 1.3, 0.5), (0.5, 1.3, 0)),
    )
    ceiling = (
        ((0, 1.5, 0), (0.5, 1.5, 0.5), (0, 1.5, 0.5)),
        ((0, 1.5, 0), (0.5, 1.5, 0), (0.5, 1.5, 0.5)),
    )
    faces = floor + ceiling if blocked else floor
    mesh = GroundMesh({"scene_class": 7, "triangles": [[list(v) for v in face] for face in faces]}, 7)
    origin, target = (0.25, 1.4, 0.25), (0.25, 1.6, 0.25)
    scene = Scene(7, origin, ground=grid, ground_mesh=mesh, require_ground_contact=True)
    parent = {"scene_class": 7, "npc": None, "turn_in_npc": {"data_id": 9, "radius": 1.0, "position": origin}}
    placement = {}
    for prefix, suffix in (("Acept", ""), ("Comit", ""), ("Tar", "0")):
        placement[prefix + "NpcSceneID" + suffix] = "7"
        placement[prefix + "NpcDataID" + suffix] = "9"
        for axis, value in zip("XYZ", target):
            placement[prefix + "Pos" + axis + suffix] = str(value)
    for key in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"):
        placement[key] = "0"
    assert grid.supports_grounded_move(origin, target)
    assert scene.accepts_move(origin, target) is not blocked
    if blocked:
        with pytest.raises(ValueError):
            guide_contact(77, placement, [parent], {7: scene})
    else:
        city, contact = guide_contact(77, placement, [parent], {7: scene})
        assert city == 7
        assert contact == {"data_id": 9, "position": list(target), "radius": 1.0}
