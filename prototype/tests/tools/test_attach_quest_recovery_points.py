"""Check that the recovery package becomes part of the composed launch profile."""

import struct

import pytest
from attach_quest_dialogues import load_profile
from attach_quest_recovery_points import attach


@pytest.mark.parametrize("selection", ['"fallback"', "[1.25, 2.5, 0.75]", "[3, 2.5, 3]"])
def test_compiled_recovery_matches_the_overlay(tmp_path, selection):
    """Preserve the launch inputs and publish only verified recovery selections."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 1.5, 10.0, 3, 3)
    floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    (tmp_path / "field.poles").write_bytes(header + floor * 9)
    (tmp_path / "frame.bin").write_bytes(b"synthetic")
    world = tmp_path / "world.toml"
    world.write_text(
        """
[scenario.inputs]
send_mask_file = "frame.bin"

[scenario.profiles.scene]
class_id = 19
spawn = [0.75, 2.5, 0.75]
ground_poles = "field.poles"
require_ground_contact = true
safe_point_fallback = [0.75, 2.5, 0.75]
""",
        encoding="utf-8",
    )
    original = world.read_bytes()
    pack = tmp_path / "pack.toml"
    pack.write_text(f"[scenario.profiles.recovery_points]\n19 = {selection}\n", encoding="utf-8")
    output = tmp_path / "compiled" / "world.toml"
    output.parent.mkdir()
    if selection == "[3, 2.5, 3]":
        with pytest.raises(ValueError, match="recovery_points for scene 19"):
            attach([world], pack, output)
        assert not output.exists()
    else:
        expected_settings, expected_scene, _ = load_profile([world, pack])
        assert attach([world], pack, output) == {19: expected_scene.recovery_point}
        compiled_settings, compiled_scene, _ = load_profile([output])
        assert compiled_settings == expected_settings
        assert compiled_scene.recovery_point == expected_scene.recovery_point
    assert world.read_bytes() == original
