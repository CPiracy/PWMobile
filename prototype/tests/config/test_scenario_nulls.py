"""Check that the null marker can suppress a default and survive editing."""

import json
from dataclasses import fields

import pytest

from pwm.config import scenes
from pwm.config.convert import convert_legacy
from pwm.config.documents import ConfigFiles
from pwm.config.profile_fields import NullMarker
from pwm.config.scenario import resolve_scenario
from pwm.game import global_game as game
from pwm.game.global_missions import parse_mission


def test_predecessor_edit(tmp_path):
    """Retain the distinction between no prerequisite and the previous mission."""
    path = tmp_path / "chain.toml"
    original = """[scenario.profiles.quest]
scene_class = 11
mission_id = 10
npc = {data_id=29,position=[1,2,3],radius=4}
action = {complete_on_accept=true}
prerequisite_id = 9 # predecessor
"""
    path.write_text(original)
    files = ConfigFiles.load([path])
    quest = files.model.scenario.profiles.quest
    quest.prerequisite_id = NullMarker(json_null=True)
    files.save()
    assert "# predecessor" in path.read_text()
    loaded = resolve_scenario(ConfigFiles.load([path]))["game_quest"]
    assert parse_mission(loaded, 9).prerequisite_id is None
    del loaded["prerequisite_id"]
    assert parse_mission(loaded, 9).prerequisite_id == 9
    files = ConfigFiles.load([path])
    files.model.scenario.profiles.quest.prerequisite_id = 9
    files.save()
    assert path.read_text() == original


def test_basic_flight_without_speed():
    """A basic aircraft has no fast flight requirement."""
    raw = {"aircraft_id": 1, "profession": 0}
    model = scenes.Flight.model_validate(raw)
    assert game.PracticeFlight.parse(model.model_dump(exclude_none=True)) == game.PracticeFlight.parse(raw)


def test_refuse_removing_commented_structure(tmp_path):
    """Report the owner and preserve nested comments when replacing a section."""
    source = tmp_path / "arena.toml"
    original = """[scenario.profiles.scene]
class_id=11
spawn=[1,2,3]
[scenario.profiles.scene.duel]
confirm_seconds=10 # invitation
prepare_seconds=5
"""
    source.write_text(original)
    files = ConfigFiles.load([source])
    files.model.scenario.profiles.scene.duel = NullMarker(json_null=True)
    with pytest.raises(ValueError, match=r"arena.toml.*scene.duel"):
        files.save()
    assert source.read_text() == original


@pytest.mark.parametrize("name", ["scene", "extra_scene", "home_scene"])
def test_optional_scene_nulls(tmp_path, name):
    """Accept nulls only for fields that the game loader accepts as nullable."""
    raw = {"class_id": 11, "spawn": [1, 2, 3], "ground_poles": None}
    raw.update(
        {
            f.name: None
            for f in fields(game.Scene)
            if f.init and f.default is None and f.name not in {"ground", "recovery_point"}
        }
    )
    source = tmp_path / "scene.json"
    source.write_text(json.dumps(raw))
    options = ["--state", "demo.db", "--game-port", "0", "--game-send-mask-file", "mask.bin"]
    if name != "scene":
        options.extend(["--game-scene", "main.json"])
    options.extend(["--game-" + name.replace("_", "-"), str(source)])
    files = convert_legacy(tmp_path / "demo.toml", options, inline=[name])
    result = resolve_scenario(files)["game_" + name]
    if name == "extra_scene":
        result = result[0]
    assert result == raw
    assert game.parse_scene(result) == game.parse_scene(raw)


@pytest.mark.parametrize(
    ("config", "runtime"),
    [
        (scenes.Npc, game.SceneNpc),
        (scenes.Duel, game.global_duels.DuelTiming),
        (scenes.Pet, game.PracticePet),
        (scenes.PetFood, game.global_pet_feeding.PracticePetFood),
        (scenes.Flight, game.PracticeFlight),
        (scenes.Army, game.PracticeArmy),
        (scenes.Battle, game.PracticeBattle),
        (scenes.Admission, game.PracticeAdmission),
        (scenes.Upgrade, game.HomeFunctionUpgrade),
        (scenes.HomeStats, game.HomeStats),
        (scenes.Door, game.global_solo_floor.Door),
        (scenes.SoloFloor, game.global_solo_floor.SoloFloor),
    ],
)
def test_scene_profile_fields(config, runtime):
    """Keep pass-through names aligned with the game constructor."""
    expected = {field.name for field in fields(runtime) if field.init}
    assert config.model_fields.keys() == expected
