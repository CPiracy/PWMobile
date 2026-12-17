"""Verify independent, reversible scenario inputs without starting the game."""

import pytest
from skills_examples import SKILLS

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings


def test_inline_profile_edits(tmp_path):
    """Move a row with its label and edit a numeric key plus a repeated coordinate.

    Args:
        tmp_path: Independent TOML fragments.
    """
    scene = tmp_path / "where.toml"
    scene.write_bytes(b"[scenario.profiles.scene]\r\nclass_id = 11\r\nspawn = [0, 0, 0] # entrance\r\n")
    rules = tmp_path / "what.toml"
    rules.write_text(
        "[scenario.profiles.title_luck_bonuses]\n"
        "71001 = 10 # rank\n"
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=29,position=[1,2,3],radius=4}\naction={complete_on_accept=true}\n"
        "mission_id = 111 # first\n"
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=29,position=[1,2,3],radius=4}\naction={complete_on_accept=true}\n"
        "mission_id = 112 # second",
        encoding="utf-8",
    )
    files = ConfigFiles.load([rules, scene])
    assert files.model == ConfigFiles.load([scene, rules]).model
    original = scene.read_bytes(), rules.read_bytes()
    files.save()
    assert original == (scene.read_bytes(), rules.read_bytes())
    profiles = files.model.scenario.profiles
    profiles.scene.spawn[1] = 4
    files.save()
    assert rules.read_bytes() == original[1]
    assert scene.read_bytes() == original[0].replace(b"[0, 0, 0]", b"[0, 4, 0]")
    profiles.title_luck_bonuses["71001"] = 20
    profiles.quest[0].mission_id = 113
    profiles.quest.reverse()
    files.save()
    updated = rules.read_text(encoding="utf-8")
    assert "71001 = 20 # rank" in updated
    assert updated.index("112 # second") < updated.index("113 # first")
    assert ConfigFiles.load([scene, rules]).model == files.model


def test_split_profile_error_reports_defining_file(tmp_path):
    """Report a bad scene key without internal union branch names.

    Args:
        tmp_path: Two documents describing the same scene.
    """
    base = tmp_path / "base.toml"
    base.write_text("[scenario.profiles.scene]\nclass_id=11\n")
    position = tmp_path / "position.toml"
    position.write_text("[scenario.profiles.scene]\nspawn=[0,0]\n")
    with pytest.raises(ValueError) as error:
        ConfigFiles.load([base, position])
    assert "position.toml" in str(error.value)
    assert "scenario.profiles.scene.spawn" in str(error.value)
    assert "SceneProfile" not in str(error.value)


def test_generated_profile_roundtrip(tmp_path):
    """Keep arbitrary authored item layouts distinct from a world reward array.

    Args:
        tmp_path: Isolated generated file.
    """
    scenario = {
        "party_follow": True,
        "world_chat_cooldown": 0,
        "inputs": {"send_mask_file": "fixture.bin"},
        "profiles": {
            "round_seasons": [{"starts_at": 1, "ends_at": 5}],
            "bag": {"slots": 2, "items": {"9": {"max_stack": 10, "bound": True}}},
            "daily_sign_in_calendar": {"starts_at": 0, "rewards": [{"silver": 10}, {"silver": 10}]},
            "extra_scene": [{"class_id": 13, "spawn": [1, 2, 3]}, "more.json"],
            "mail": [
                {
                    "guid": 123,
                    "role_id": 1,
                    "writer": "Mentor",
                    "content": "Welcome",
                    "sent_at": 1,
                    "item_id": 9,
                    "quantity": 1,
                }
            ],
            "craft": SKILLS["craft"],
        },
    }
    settings = Settings.model_validate({"scenario": scenario})
    path = tmp_path / "generated.toml"
    files = ConfigFiles.create(path, settings)
    assert files.model.scenario.model_dump(exclude_none=True, exclude_defaults=True) == scenario
    before = path.read_bytes()
    files.save()
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("section", "line", "key"),
    [
        ("scenario", "world_id=true", "world_id"),
        ("scenario", "scene_players=1", "scene_players"),
        ("scenario", "nearby_chat_radius=inf", "nearby_chat_radius"),
        ("scenario", "unknown=true", "unknown"),
        ("scenario.inputs", "accounts_file={password='secret'}", "accounts_file"),
        ("scenario.inputs", "tls_key=1", "tls_key"),
        ("scenario.profiles", "shop=1", "shop"),
        ("scenario.profiles", "shop={json_null=true}", "shop"),
        ("scenario.profiles", "shop={entry={json_null=false}}", "shop"),
        ("scenario.profiles", "mail={}", "mail"),
        ("scenario.profiles", "round_seasons=[{starts_at=4, ends_at=3}]", "round_seasons"),
        ("scenario.profiles", "story_timing={command='skip',duration_seconds=0}", "story_timing"),
        ("scenario.profiles", "scene={class_id=11,spawn=[1,2]}", "scene"),
        ("scenario.profiles", "scene={class_id=11,spawn=[1,2,3],typo=true}", "scene"),
    ],
)
def test_invalid_scenario(tmp_path, section, line, key):
    """Diagnose the file and profile for invalid standalone scenario types.

    Args:
        tmp_path: Temporary config directory.
        section: TOML section.
        line: Invalid content.
        key: Expected diagnostic key.
    """
    path = tmp_path / "bad.toml"
    path.write_text(f"[{section}]\n{line}", encoding="utf-8")
    with pytest.raises(ValueError, match=rf"bad.toml.*{key}"):
        ConfigFiles.load([path])
