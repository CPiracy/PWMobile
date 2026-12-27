"""Test one-way migration from legacy launch arguments without opening listeners."""

import json
from pathlib import Path

import pytest

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import Inputs, Scenario, argument_name, resolve_scenario
from pwm.config.world import game_options, parse_options


def test_all_references_without_opening_resources(tmp_path):
    """Check all compatible switches and keep external resources outside TOML.

    Args:
        tmp_path: Temporary profile directory.
    """
    from pwm.config.convert import LEGACY_PROFILES, convert_legacy

    flags = ["--state", str(tmp_path / "world.db"), "--port", "0", "--game-port", "0", "--allow-registration"]
    switches = {
        key: (True if bool in getattr(field.annotation, "__args__", ()) else 1)
        for key, field in Scenario.model_fields.items()
        if key not in {"inputs", "profiles", "daily_sign_in"}
    }
    switches["guide_delivery_limits"] = [5, 23]
    switches["local_derivatives"] = [21, 42]
    for key, value in switches.items():
        flags.append("--" + argument_name(key).replace("_", "-"))
        if isinstance(value, list):
            flags.extend(map(str, value))
        elif value is not True:
            flags.append(str(value))
    references = (*Inputs.model_fields, *LEGACY_PROFILES)
    for key in references:
        flags.extend(["--" + argument_name(key).replace("_", "-"), str(tmp_path / key)])
    path = tmp_path / "many.toml"
    files = convert_legacy(path, flags)
    values = resolve_scenario(files)
    assert set(values) == {argument_name(key) for key in (*switches, *references)}
    assert files.model.server.database == "world.db"
    assert files.model.server.api_port == files.model.server.game_port == 0
    assert files.model.server.allow_registration
    for key in switches:
        assert values[argument_name(key)] == switches[key]
    for key in references:
        expected = tmp_path / key
        assert values[argument_name(key)] == ([expected] if key == "extra_scene" else expected)
    files.save()
    assert [item.name for item in tmp_path.iterdir()] == ["many.toml"]


def test_inline_quest_and_scene_paths(tmp_path):
    """Preserve explicit nulls, scene arrays and terrain ownership when moving presets.

    Args:
        tmp_path: Temporary source and destination trees.
    """
    from pwm.config.convert import convert_legacy

    source = tmp_path / "original"
    source.mkdir()
    target = tmp_path / "separate"
    target.mkdir()
    scene = {"class_id": 11, "spawn": [1, 2, 3]}
    extra = {
        "class_id": 12,
        "spawn": [1, 2, 3],
        "ground_poles": "terrain.bin",
        "ground_mesh": ["floor.json", "roof.json"],
    }
    quests = [
        {
            "mission_id": 21,
            "scene_class": 11,
            "npc": None,
            "prerequisite_id": None,
            "turn_in_npc": {"data_id": 29, "position": [1, 2, 3], "radius": 4},
            "action": {"complete_on_accept": True},
        },
        {
            "mission_id": 22,
            "scene_class": 11,
            "npc": {"data_id": 29, "position": [1, 2, 3], "radius": 4},
            "action": {"complete_on_accept": True},
        },
    ]
    args = ["--state", str(source / "lab.db"), "--game-port", "0", "--game-send-mask-file", str(source / "mask.bin")]
    for name, value in (("scene", scene), ("extra-scene", extra), ("quest", quests)):
        file = source / f"{name}.json"
        file.write_text(json.dumps(value), encoding="utf-8")
        args.extend([f"--game-{name}", str(file)])
    args.extend(["--game-extra-scene", str(source / "scene.json"), "--game-daily-sign-in"])
    path = target / "test.toml"
    files = convert_legacy(path, args, inline=["scene", "extra_scene", "quest"])
    files.save()
    stored = ConfigFiles.load([path])
    options = resolve_scenario(stored)
    assert options["game_scene"] == scene
    assert options["game_daily_sign_in"] is True
    expected = dict(
        extra,
        ground_poles=str(source / "terrain.bin"),
        ground_mesh=[str(source / "floor.json"), str(source / "roof.json")],
    )
    assert options["game_extra_scene"] == [expected, scene]
    assert options["game_quest"] == quests
    assert options["game_send_mask_file"] == source / "mask.bin"
    assert not (source / "lab.db").exists()
    assert not (source / "mask.bin").exists()


def test_recovery_points_cannot_be_requested_from_a_legacy_launch(tmp_path):
    """Reject the TOML-only override before trying to locate an input file.

    Args:
        tmp_path: Destination for the converted scenario.
    """
    from pwm.config.convert import convert_legacy

    output = tmp_path / "legacy.toml"
    with pytest.raises(ValueError, match="legacy profile inputs.*recovery_points"):
        convert_legacy(output, ["--state", "world.db"], inline=["recovery_points"])
    assert not output.exists()


@pytest.mark.parametrize("key", list(Inputs.model_fields))
def test_never_embed_external_inputs(tmp_path, key):
    """Only authored profiles may be selected for embedding.

    Args:
        tmp_path: Isolated migration directory.
        key: External input name.
    """
    from pwm.config.convert import convert_legacy

    path = tmp_path / "unsafe.toml"
    with pytest.raises(ValueError, match=key):
        convert_legacy(path, ["--state", "world.db"], inline=[key])
    assert not path.exists()


@pytest.mark.parametrize(
    "content",
    [
        '{"secret":"never-print"}',
        '{"id":7,"id":2}',
        '{"json_null":true}',
        '{"key":NaN}',
        '{"rows":[{"password":"never-print"}]}',
        '"path.json"',
        "null",
    ],
)
def test_invalid_inline_data_is_not_written(tmp_path, content):
    """Refuse ambiguous or sensitive values without echoing their contents.

    Args:
        tmp_path: Temporary input directory.
        content: Unsafe or malformed profile.
    """
    from pwm.config.convert import convert_legacy

    profile = tmp_path / "world.json"
    profile.write_text(content, encoding="utf-8")
    path = tmp_path / "launch.toml"
    with pytest.raises(ValueError) as error:
        convert_legacy(path, ["--state", "world.db", "--story-timing", str(profile)], inline=["story_timing"])
    assert "never-print" not in str(error.value)
    assert "world.json" in str(error.value)
    assert not path.exists()


@pytest.mark.parametrize("amount", [1, 42])
def test_numeric_voucher_named_json_null(tmp_path, amount):
    """Keep numeric voucher amounts distinct from explicit nulls across files.

    Args:
        tmp_path: Temporary exercise directory.
        amount: Positive credit, including the integer equal to True in Python.
    """
    from pwm.config.convert import convert_legacy

    source = tmp_path / "vouchers.json"
    source.write_text(json.dumps({"json_null": amount}))
    args = [
        "--state",
        "demo.db",
        "--game-port",
        "0",
        "--game-scene",
        "scene.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-vouchers",
        str(source),
    ]
    path = tmp_path / "world.toml"
    files = convert_legacy(path, args, inline=["vouchers"])
    assert resolve_scenario(files)["game_vouchers"] == {"json_null": amount}
    other = tmp_path / "other.toml"
    other.write_bytes(b"scenario.profiles.vouchers.example = 5 # Note\n")
    files = ConfigFiles.load([other, path])
    files.model.scenario.profiles.vouchers["json_null"] = 7
    files.save()
    assert other.read_bytes() == b"scenario.profiles.vouchers.example = 5 # Note\n"
    assert resolve_scenario(ConfigFiles.load([path, other]))["game_vouchers"] == {"json_null": 7, "example": 5}


def test_boolean_voucher_rejected(tmp_path):
    """Reject explicit null markers where a positive credit is required.

    Args:
        tmp_path: Temporary exercise directory.
    """
    path = tmp_path / "world.toml"
    path.write_text("[scenario.profiles.vouchers]\njson_null = true\n")
    with pytest.raises(ValueError, match="vouchers"):
        ConfigFiles.load([path])


def test_preserve_existing_output(tmp_path):
    """Never overwrite the original launch file.

    Args:
        tmp_path: Existing document directory.
    """
    from pwm.config.convert import convert_legacy

    output = tmp_path / "keep.toml"
    output.write_bytes(b"# hand-edited\n")
    with pytest.raises(FileExistsError):
        convert_legacy(output, ["--state", "world.db"])
    assert output.read_bytes() == b"# hand-edited\n"


def test_real_authored_exercises(tmp_path):
    """Compare local authored examples across the legacy and TOML loading paths.

    Args:
        tmp_path: Temporary converted settings and synthetic mask.
    """
    from pwm.config.convert import convert_legacy

    data = Path(__file__).parents[3] / "experiments"
    scene = tmp_path / "scene.json"
    scene.write_text('{"class_id":600,"spawn":[1,2,3]}')
    mask = tmp_path / "test.bin"
    mask.write_bytes(b"synthetic")
    args = [
        "--state",
        str(tmp_path / "never-created.db"),
        "--game-port",
        "0",
        "--game-scene",
        str(scene),
        "--game-send-mask-file",
        str(mask),
        "--game-practice",
        str(data / "progression_profiles/global-17990-inspired-blademaster.json"),
        "--game-quest",
        str(data / "mission_profiles/lab-global-17990-tellus-starters.json"),
    ]
    files = convert_legacy(tmp_path / "lab.toml", args, inline=["scene", "practice", "quest"])
    options = dict(api_port=8060, game_port=0, allow_registration=False, require_game=False)
    _, old = parse_options(args, database=None, **options)
    _, new = parse_options([], database=":memory:", scenario=resolve_scenario(files), **options)
    assert game_options(old) == game_options(new)


@pytest.mark.parametrize(
    "key,relative",
    [
        ("scene", "scene_profiles/global-archosaur-city.json"),
        ("scene", "scene_profiles/lab-global-17990-tellus-600.json"),
        ("practice", "progression_profiles/global-17990-inspired-blademaster.json"),
        ("progression", "progression_profiles/global-17990-jd-conquest-early.json"),
        ("quest", "mission_profiles/global-17990-tellus-5605.json"),
        ("quest", "mission_profiles/interaction.json"),
        ("quest", "mission_profiles/lab-global-17990-lost-sword.json"),
        ("quest", "mission_profiles/lab-global-17990-tellus-5606.json"),
        ("quest", "mission_profiles/lab-global-17990-tellus-starters.json"),
    ],
)
def test_authored_profile_content(tmp_path, key, relative):
    """Preserve every value and terrain reference before opening any client resource.

    Args:
        tmp_path: Destination for the isolated migration.
        key: Scenario profile option.
        relative: Fixture path within experiments.
    """
    from pwm.config.convert import convert_legacy

    original = Path(__file__).parents[3] / "experiments" / relative
    expected = json.loads(original.read_text(encoding="utf-8-sig"))
    if key == "scene" and "ground_poles" in expected:
        expected["ground_poles"] = str((original.parent / expected["ground_poles"]).resolve())
    flags = ["--state", "test.db", "--game-port", "0", "--game-send-mask-file", "mask.bin"]
    if key != "scene":
        flags.extend(["--game-scene", "reference.json"])
    flags.extend(["--game-" + key, str(original)])
    output = tmp_path / "example.toml"
    convert_legacy(output, flags, inline=[key])
    generated = output.read_bytes()
    files = ConfigFiles.load([output])
    assert resolve_scenario(files)[argument_name(key)] == expected
    files.save()
    assert output.read_bytes() == generated


@pytest.mark.parametrize("recipe", ["upgrade", "compose"])
def test_inline_sacred_book_null_recipes(tmp_path, recipe):
    """Distinguish a missing upgrade from an invalid composition during migration.

    Args:
        tmp_path: Isolated legacy profile and destination.
        recipe: Optional operation with an explicit legacy null.
    """
    from types import SimpleNamespace

    from pwm.config.convert import convert_legacy
    from pwm.game.global_sacred_books import parse_sacred_books

    source = tmp_path / "books.json"
    original = {"1": {"item_id": 12, "luck_bonus": 5, recipe: None}}
    source.write_text(json.dumps(original), encoding="utf-8")
    args = [
        "--state",
        "lesson.db",
        "--game-port",
        "0",
        "--game-scene",
        "room.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-bag",
        "bag.json",
        "--game-sacred-books",
        str(source),
    ]
    bag = SimpleNamespace(items={12})
    path = tmp_path / "books.toml"
    if recipe == "compose":
        with pytest.raises(ValueError, match="compose"):
            parse_sacred_books(original, bag)
        with pytest.raises(ValueError, match="compose"):
            convert_legacy(path, args, inline=["sacred_books"])
        assert not path.exists()
        return
    expected = parse_sacred_books(original, bag)
    files = convert_legacy(path, args, inline=["sacred_books"])
    before = path.read_bytes()
    files.save()
    assert path.read_bytes() == before
    restored = resolve_scenario(ConfigFiles.load([path]))["game_sacred_books"]
    assert restored == original
    assert parse_sacred_books(restored, bag) == expected


def test_inline_quest_cannot_reinterpret_json_strings_as_external_paths(tmp_path):
    """Keep JSON paths as legacy references rather than inline quest entries."""
    from pwm.config.convert import convert_legacy

    original = tmp_path / "source"
    destination = tmp_path / "target"
    original.mkdir()
    destination.mkdir()
    source = original / "quest.json"
    source.write_text(json.dumps(["part.json"]), encoding="utf-8")
    (original / "part.json").write_text("{}", encoding="utf-8")
    flags = [
        "--state",
        str(original / "world.db"),
        "--game-port",
        "0",
        "--game-scene",
        str(original / "scene.json"),
        "--game-send-mask-file",
        str(original / "mask.bin"),
        "--game-quest",
        str(source),
    ]
    reference = convert_legacy(destination / "reference.toml", flags)
    assert resolve_scenario(reference)["game_quest"] == source
    assert reference.model.scenario.profiles.quest == "../source/quest.json"
    output = destination / "inline.toml"
    with pytest.raises(ValueError, match="quest.json.*quest object"):
        convert_legacy(output, flags, inline=["quest"])
    assert not output.exists()
    assert json.loads(source.read_text()) == ["part.json"]
