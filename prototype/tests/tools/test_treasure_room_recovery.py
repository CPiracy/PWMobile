"""Exercise recovery in each authored treasure room lacking its own return point."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from attach_treasure_hunts import add_hunt_scenes

from pwm.config.base import read_profile_document

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/treasure-hunt-pack.toml"


@pytest.mark.parametrize("zone", read_profile_document(PACK)["zones"])
def test_room_reuses_verified_safe_spawn_when_the_catalog_has_no_usable_return(zone, tmp_path):
    """Preserve the public copy and provide the private instance with an independent safe fallback."""
    source, key = zone["scene_class"], zone["copy_scene"]
    spawn = (124.93, 305.0, 92.94)
    scene = {"class_id": source, "spawn": list(spawn), "ground_poles": "surface.poles"}
    profiles = {"scene": scene, "extra_scene": []}
    document = {"scenario": {"profiles": profiles}}
    with (
        patch("attach_treasure_hunts.localized_rows", return_value={}),
        patch("attach_treasure_hunts.terrain_file_index", return_value={}),
    ):
        add_hunt_scenes(document, tmp_path, {source: SimpleNamespace(spawn=spawn)}, {"zones": [zone]}, {}, {key: []})
    (room,) = profiles["extra_scene"]
    assert room["class_id"] == key
    assert room["safe_point_fallback"] == room["spawn"] == list(spawn)
    assert room["exit_to"] == source and "safe_point_fallback" not in scene
