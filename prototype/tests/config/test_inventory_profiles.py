"""Preserve local item definitions and combat rules independently of client resources."""

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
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
