"""Check nested scene schemas against legacy fixtures and scene parsing."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.config.convert import convert_legacy
from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import SceneProfile, resolve_scenario
from pwm.game.global_game import GlobalGameServer, Scene, parse_scene


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        ("intro_cutscene", 0),
        ("start_professions", [True]),
        ("npcs", [{"server_id": "11"}]),
        ("duel", {"prepare_seconds": False}),
        ("practice_flight", {"aircraft_id": 1}),
        ("practice_pet", {"data_id": 1}),
        ("practice_admission", {"scene_class": 7, "battle": {"start_at": 1}}),
        ("copy_reward", {"role_ids": [1, 2], "item_id": 9}),
        ("jump_landing", {"mission_id": 8, "position": [1, 2]}),
        ("mission_portal", [{"source": [1, 2, 3]}]),
        ("home_function_upgrade", {"old_guid": 1}),
        ("home_stats", {"level": "1"}),
        ("solo_floor", {"layer": 1, "region": False}),
    ],
)
def test_invalid_scene_details(key, invalid):
    """Reject missing or incorrectly typed nested fields in each optional section."""
    with pytest.raises(ValidationError):
        SceneProfile.model_validate({"class_id": 11, "spawn": [1, 2, 3], key: invalid})


def test_scene_playback(tmp_path):
    """Verify nested actors, duel timing and pet food without external terrain."""
    scene = {
        "class_id": 11,
        "spawn": [1, 2, 3],
        "start_professions": [1, 3],
        "intro_cutscene": 8123,
        "duel": {"confirm_seconds": 10, "prepare_seconds": 5},
        "npcs": [{"server_id": 7, "data_id": 21, "position": [1, 2, 3], "level": 1, "force": 0}],
        "practice_pet": {
            "role_id": 1,
            "data_id": 5,
            "name": "Fawn",
            "tame_target_id": 7,
            "food": {"group_id": 1, "item_id": 9, "increase": 2, "max_hunger": 5},
        },
    }
    target = tmp_path / "arena.toml"
    model = Settings.model_validate({"scenario": {"profiles": {"scene": scene}}})
    ConfigFiles.create(target, model)
    loaded = resolve_scenario(ConfigFiles.load([target]))["game_scene"]
    assert loaded == scene
    assert parse_scene(loaded) == parse_scene(scene)


@pytest.mark.parametrize(
    "source",
    sorted((Path(__file__).resolve().parents[3] / "experiments/scene_profiles").glob("*.json")),
    ids=lambda path: path.name,
)
def test_original_scenes(tmp_path, source):
    """Keep authored scene metadata without copying client terrain."""
    original = json.loads(source.read_text(encoding="utf-8"))
    options = [
        "--state",
        "test.db",
        "--game-port",
        "0",
        "--game-scene",
        str(source),
        "--game-send-mask-file",
        "mask.bin",
    ]
    files = convert_legacy(tmp_path / "scene.toml", options, inline=["scene"])
    loaded = resolve_scenario(files)["game_scene"]
    if "ground_poles" in original:
        original["ground_poles"] = str((source.parent / original["ground_poles"]).resolve())
    assert loaded == original


def test_extra_public_lines_are_optional_and_bounded():
    """Load a single open template with an explicit extra line count."""
    profile = {"class_id": 11, "spawn": [1, 2, 3], "instance": 0, "extra_lines": 2}
    authored = SceneProfile.model_validate(profile).model_dump(exclude_none=True)
    assert parse_scene(authored).extra_lines == 2
    limited = SceneProfile.model_validate(profile | {"line_limit": 50})
    assert parse_scene(limited.model_dump(exclude_none=True)).line_limit == 50
    for limit in (0, -1, True, 2**31):
        with pytest.raises(ValidationError):
            SceneProfile.model_validate(profile | {"line_limit": limit})
    with pytest.raises(ValueError):
        parse_scene(profile | {"extra_lines": 0, "line_limit": 1})
    assert parse_scene({"class_id": 11, "spawn": [1, 2, 3]}).extra_lines == 0
    for count in (-1, True, 2**31):
        with pytest.raises(ValidationError):
            SceneProfile.model_validate(profile | {"extra_lines": count})
    with pytest.raises(ValueError):
        parse_scene(profile | {"exit_to": 12})


def test_copy_reward_can_follow_the_admitted_party(tmp_path):
    """Resolve the live roster marker from TOML without preassigned character IDs."""
    config = tmp_path / "rooms.toml"
    config.write_text(
        """[scenario.profiles.scene]
class_id = 43
spawn = [0, 0, 0]
exit_to = 6
copy_progress = true
copy_deadline = 1100
copy_reward = { role_ids = "participants", item_id = 11002, quantity = 1 }
""",
        encoding="utf-8",
    )
    files = ConfigFiles.load([config])
    scene = parse_scene(resolve_scenario(files)["game_scene"])
    assert scene.copy_reward["role_ids"] == "participants"


@pytest.mark.parametrize(
    ("instance", "extra_lines", "valid"),
    [
        (2**31 - 1, 0, True),
        (2**31 - 2, 1, True),
        (0, 2**31 - 1, True),
        (2**31 - 1, 1, False),
        (1, 2**31 - 1, False),
    ],
)
@pytest.mark.parametrize("entrypoint", ["profile", "preflight", "runtime"])
def test_public_line_range_is_validated_when_loading_scene(tmp_path, instance, extra_lines, valid, entrypoint):
    """Check the final public line index before accepting a scene definition.

    Args:
        instance: First public line index.
        extra_lines: Number of additional public lines.
        valid: Whether the final line fits signed int32.
        entrypoint: Authored profile parsing, preflight or runtime registration.
        tmp_path: Disposable directory for the local server database.
    """
    profile = {"class_id": 11, "spawn": [1, 2, 3], "instance": instance, "extra_lines": extra_lines}

    def load():
        if entrypoint == "profile":
            return parse_scene(SceneProfile.model_validate(profile).model_dump(exclude_none=True))
        scene = Scene(**profile)
        if entrypoint == "preflight":
            acceptance_gaps(scene, {"scene_players": True})
        else:
            with (
                LocalWorldServer(
                    tmp_path / "line.sqlite3", port=0, accounts={"local": "local-line-registry-fixture-key-123456"}
                ) as web,
                GlobalGameServer(web, 0, scene, send_mask=b"fixture", scene_players=True),
            ):
                pass
        return scene

    if valid:
        scene = load()
        assert scene.instance == instance and scene.extra_lines == extra_lines
    else:
        with pytest.raises(ValueError, match="^Public line range exceeds signed int32$"):
            load()


def test_highest_public_line_remains_available_after_restart(tmp_path):
    """Resolve the last valid line with its base template metadata after restart.

    Args:
        tmp_path: Disposable directory for the local server database.
    """
    base = Scene(11, (0, 0, 0), instance=2**31 - 2, extra_lines=1, line_limit=3)
    with LocalWorldServer(
        tmp_path / "line.sqlite3", port=0, accounts={"local": "local-highest-line-fixture-key-123456"}
    ) as web:
        with GlobalGameServer(web, 0, base, send_mask=b"fixture", scene_players=True) as game:
            highest = game.public_line_scene(base, 2**31 - 1)
            assert (highest.instance, highest.extra_lines, highest.line_limit) == (2**31 - 1, 1, 3)
        with GlobalGameServer(web, 0, base, send_mask=b"fixture", scene_players=True) as game:
            restored = game.public_line_scene(game.scenes[base.class_id], highest.instance)
            assert (restored.instance, restored.extra_lines, restored.line_limit) == (2**31 - 1, 1, 3)
