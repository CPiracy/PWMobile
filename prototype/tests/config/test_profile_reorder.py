"""Keep annotations on scenario references while preserving positional labels."""

import pytest

from pwm.config.documents import ConfigFiles

PATH = '  "room.json", # Room'
INLINE = "  {class_id=4, spawn=[1,2,3]}, # Village"
SCENES = "[scenario.profiles]\nextra_scene = [\n"
AIRBUS = """[[scenario.profiles.airbus]]
line_id = 0
scene_class = 11
position = [
  1, # X
  2, # Y
  3, # Z
]
radius = 4
create_mission = {json_null=true}
remove_mission = {json_null=true}
unlock_missions = [
  8, # First mountain
  9, # Valley
  8, # Second mountain
]
"""


@pytest.mark.parametrize("other", [INLINE, '  "village.json", # Village'])
def test_move_scene_with_label(tmp_path, other):
    """Move a scene with its name, preserving equal paths in source order.

    Args:
        tmp_path: Isolated directory for two independent documents.
        other: Second scene supplied as an object or an external file.
    """
    path = tmp_path / "scenes.toml"
    server = tmp_path / "start.toml"
    server.write_bytes(b"server.api_port=0 # local\n")
    rows = [PATH, other, PATH + " again"]
    path.write_bytes((SCENES + "\n".join(rows) + "\n]\n").replace("\n", "\r\n").encode())
    files = ConfigFiles.load([server, path])
    scenes = files.model.scenario.profiles.extra_scene
    scenes[:] = [scenes[1], scenes[2], scenes[0]]
    files.save()
    expected = SCENES + "\n".join([other, PATH, PATH + " again"]) + "\n]\n"
    assert path.read_bytes() == expected.replace("\n", "\r\n").encode()
    assert server.read_bytes() == b"server.api_port=0 # local\n"
    assert ConfigFiles.load([path, server]).model == files.model
    if other == INLINE:
        scenes[0].spawn[1] = 27
        files.save()
        assert "spawn=[1,27,3]" in path.read_text()


def test_move_missions_but_keep_axis_labels(tmp_path):
    """Move duplicate IDs stably and edit coordinates by position.

    Args:
        tmp_path: Directory for the inline airbus profile.
    """
    path = tmp_path / "airbus.toml"
    path.write_bytes(AIRBUS.encode())
    files = ConfigFiles.load([path])
    route = files.model.scenario.profiles.airbus[0]
    route.position.reverse()
    route.unlock_missions[:] = [9, 8, 8]
    files.save()
    expected = (
        AIRBUS.replace("1, # X", "3, # X")
        .replace("3, # Z", "1, # Z")
        .replace("  8, # First mountain\n  9, # Valley", "  9, # Valley\n  8, # First mountain")
    )
    assert path.read_bytes() == expected.encode()
    route.unlock_missions[1] = 12
    files.save()
    assert path.read_bytes() == expected.replace("8, # First", "12, # First").encode()


@pytest.mark.parametrize("standalone", [False, True])
def test_ambiguous_move_leaves_both_files_untouched(tmp_path, standalone):
    """Refuse an ambiguous edit before writing a sibling document.

    Args:
        tmp_path: Directory containing both source documents.
        standalone: Either leave an unattached comment or change a moving ID.
    """
    path = tmp_path / "airbus.toml"
    server = tmp_path / "start.toml"
    server.write_bytes(b"server.api_port=0\n")
    source = AIRBUS.replace("  8, # First", "  # Mountains\n  8, # First") if standalone else AIRBUS
    path.write_bytes(source.encode())
    files = ConfigFiles.load([server, path])
    files.model.server.api_port = 5
    route = files.model.scenario.profiles.airbus[0]
    route.unlock_missions[:] = [9, 8, 8] if standalone else [9, 12, 8]
    with pytest.raises(ValueError, match=r"airbus\.toml.*scenario\.profiles\.airbus.*comment"):
        files.save()
    assert server.read_bytes() == b"server.api_port=0\n"
    assert path.read_bytes() == source.encode()


def test_mission_references_and_attack_bounds(tmp_path):
    """Keep mission names with IDs and leave the minimum and maximum labels in place.

    Args:
        tmp_path: Directory for independent quest and inventory sections.
    """
    source = """[scenario.profiles.quest]
scene_class = 11
mission_id = 10
npc = {json_null=true}
action = {complete_on_accept=true}
prerequisite_any_of = [
  1, # Forest
  2, # Tower
]
[scenario.profiles.bag]
slots = 5
physical_attack_base = [
  1, # Low
  2, # High
]
items = {1 = {bound=true}}
"""
    path = tmp_path / "settings.toml"
    path.write_bytes(source.encode())
    files = ConfigFiles.load([path])
    profiles = files.model.scenario.profiles
    profiles.quest.prerequisite_any_of.reverse()
    profiles.bag.physical_attack_base.reverse()
    files.save()
    expected = source.replace("1, # Forest\n  2, # Tower", "2, # Tower\n  1, # Forest")
    assert path.read_bytes() == expected.replace("1, # Low", "2, # Low").replace("2, # High", "1, # High").encode()
