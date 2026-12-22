"""Preserve local item definitions and combat rules independently of client resources."""

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.inventory import FASHION_COLOR_SLOTS
from pwm.config.models import Settings
from pwm.config.scenario import Profiles, resolve_scenario
from pwm.game.global_combat import parse_combat
from pwm.game.global_game import parse_scene
from pwm.game.global_inventory import parse_bag


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        ("bag", {"slots": 2, "items": {"9": {"bound": "yes"}}}),
        ("bag", {"slots": 2, "items": {"9": {"bound": True, "unknown": 22}}}),
        ("bag", {"slots": 2, "items": {"9": {"bound": False, "max_stack": 1, "equipment_slot": 4}}}),
        ("combat", {"attacks": [{"profession": 0}], "targets": []}),
        ("combat", {"attacks": [], "targets": [{"scene_class": 1, "server_id": 2, "hp": True}]}),
    ],
)
def test_invalid_catalog_rows(key, invalid):
    """Refuse mixed CDN overrides, unknown fields and incomplete attacks."""
    with pytest.raises(ValidationError):
        Profiles.model_validate({key: invalid})


def test_authored_combat_and_inventory(tmp_path):
    """Load a weighted drop table, timed target and local inventory through the original parsers."""
    npc = {"server_id": 7, "data_id": 21, "position": [1, 2, 3], "level": 1, "force": 0}
    scene = parse_scene({"class_id": 11, "spawn": [1, 2, 3], "npcs": [npc]})
    bag = {"slots": 3, "items": {"9": {"max_stack": 12, "bound": False, "discardable": True}}}
    combat = {
        "attacks": [{"skill_id": 9, "min_level": 1, "damage": 5, "cooldown_ms": 100, "profession": 0, "radius": 4}],
        "targets": [{"scene_class": 11, "server_id": 7, "hp": 8, "shared_respawn_ms": 500, "victory_drop_pool_id": 1}],
        "victory_drop_pools": {"1": {"entries": [{"item_id": 9, "quantity": 1, "weight": 20}], "no_drop_weight": 80}},
    }
    model = Settings.model_validate({"scenario": {"profiles": {"bag": bag, "combat": combat}}})
    target = tmp_path / "encounter.toml"
    ConfigFiles.create(target, model)
    loaded = resolve_scenario(ConfigFiles.load([target]))
    assert loaded["game_combat"] == combat
    assert loaded["game_bag"] == bag
    assert parse_bag(loaded["game_bag"]) == parse_bag(bag)
    assert parse_combat(loaded["game_combat"], {11: scene}, {}) == parse_combat(combat, {11: scene}, {})


@pytest.mark.parametrize("color_count", [None, 1, 3, FASHION_COLOR_SLOTS])
def test_authored_timed_mount_preserves_color_count(tmp_path, color_count):
    """Keep authored wardrobe slot counts through resolution and inventory parsing.

    Args:
        tmp_path: Isolated directory for the TOML round trip.
        color_count: Optional number of wardrobe slots in the authored item.
    """
    cosmetic = {"fashion_id": 900201, "color_id": 7, "duration_seconds": 3600}
    if color_count is not None:
        cosmetic["color_count"] = color_count
    bag = {"slots": 2, "items": {"900101": {"max_stack": 1, "bound": True, "mount_skin": cosmetic}}}
    model = Settings.model_validate({"scenario": {"profiles": {"bag": bag}}})
    target = tmp_path / "mount.toml"
    ConfigFiles.create(target, model)
    loaded = resolve_scenario(ConfigFiles.load([target]))["game_bag"]
    assert loaded == bag
    skin = parse_bag(loaded).items[900101].mount_skin
    assert skin.color_count == (color_count or 1)
    assert skin.wardrobe_entry()["f3"] == [True] + [False] * (skin.color_count - 1)


@pytest.mark.parametrize("color_count", [0, -1, FASHION_COLOR_SLOTS + 1, True, 1.5, "3"])
def test_authored_timed_mount_rejects_invalid_color_count(color_count):
    """Reject zero, noninteger and unbounded wardrobe slot lists.

    Args:
        color_count: Invalid authored wardrobe slot count.
    """
    cosmetic = {"fashion_id": 900201, "color_id": 7, "duration_seconds": 3600, "color_count": color_count}
    bag = {"slots": 2, "items": {"900101": {"max_stack": 1, "bound": True, "mount_skin": cosmetic}}}
    with pytest.raises(ValidationError, match="color_count"):
        Settings.model_validate({"scenario": {"profiles": {"bag": bag}}})
    with pytest.raises(ValueError, match="timed mount appearance"):
        parse_bag(bag)
