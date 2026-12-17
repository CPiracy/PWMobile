"""Keep authored costs in the scenario and absent outputs in world rules."""

from copy import deepcopy

import pytest
from skills_examples import SKILLS

from pwm.config.craft import complete_craft
from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import resolve_scenario
from pwm.game.global_craft import parse_craft
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.global_item_combine import parse_item_combine


@pytest.fixture
def split_profiles():
    """Split the outputs from a valid pair of legacy exercises."""
    craft = deepcopy(SKILLS["craft"])
    combine = deepcopy(SKILLS["item_combine"])
    del craft["source"]["item_id"], craft["source"]["quantity"], craft["recipe"]["quantity"]
    del combine["1"]["product"]
    return {
        "scenario": {"profiles": {"craft": craft, "item_combine": combine}},
        "craft": {
            "gather": {"8": {"items": [{"id": 9, "quantity": 3}]}},
            "produce": {"10": {"items": [{"id": 10, "quantity": 1}]}},
            "combine": {"1": {"items": [{"id": 10, "quantity": 1}]}},
        },
    }


def test_complete_inline_outputs(tmp_path, split_profiles):
    """Apply each configured output once, without changing the editable inputs."""
    settings = Settings.model_validate(split_profiles)
    files = ConfigFiles.create(tmp_path / "rules.toml", settings)
    profiles = resolve_scenario(files)
    craft, combine = complete_craft(files.model.craft, profiles["game_craft"], profiles["game_item_combine"])
    bag = BagProfile(4, {9: BagItem(99, False), 10: BagItem(99, False)})
    assert parse_craft(craft, bag) == parse_craft(SKILLS["craft"], bag)
    assert parse_item_combine(combine, bag) == parse_item_combine(SKILLS["item_combine"], bag)
    assert profiles["game_craft"] == split_profiles["scenario"]["profiles"]["craft"]
    assert profiles["game_item_combine"] == split_profiles["scenario"]["profiles"]["item_combine"]


def test_missing_output_owner(tmp_path):
    """Report the document defining the formula when a product is absent."""
    server = tmp_path / "server.toml"
    server.write_text('[server]\ndatabase="local.db"')
    formula = tmp_path / "formula.toml"
    formula.write_text("[scenario.profiles.item_combine.1]\nmaterial=9\nquantity=3")
    with pytest.raises(ValueError, match=r"formula.toml.*scenario.profiles.item_combine.1.*craft.combine.1"):
        ConfigFiles.load([server, formula])


@pytest.mark.parametrize("section", ["gather", "produce", "combine"])
def test_missing_inline_outputs(split_profiles, section):
    """Keep the original fail-fast behavior when neither document provides the output."""
    del split_profiles["craft"][section]
    with pytest.raises(ValueError, match=f"craft.{section}"):
        Settings.model_validate(split_profiles)
