"""Verify typed skill and equipment scenarios against the existing game parsers."""

import pytest
from pydantic import ValidationError
from skills_examples import SKILLS

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import Profiles
from pwm.game import global_eidolons, global_meridians, global_talismans
from pwm.game.global_artifacts import ArtifactPack
from pwm.game.global_card_formation import CardFormation
from pwm.game.global_constellation import Constellation
from pwm.game.global_craft import parse_craft
from pwm.game.global_fate_charms import CharmProfile
from pwm.game.global_guild_training import parse_training
from pwm.game.global_inventory import BagItem, BagProfile, EquipmentRule
from pwm.game.global_item_combine import parse_item_combine
from pwm.game.global_sacred_books import parse_sacred_books
from pwm.game.global_starplate import Starplate


@pytest.mark.parametrize("key", SKILLS)
def test_unknown_skill_field(key):
    """Catch misspelled field names in authored profiles."""
    with pytest.raises(ValidationError):
        Profiles.model_validate({key: SKILLS[key] | {"unexpected": True}})


def test_skill_loaders(tmp_path):
    """Verify that each existing game loader can consume its typed round trip."""
    bag = BagProfile(
        4,
        {9: BagItem(99, False), 10: BagItem(99, False), 11: BagItem(1, True), 12: BagItem(1, True)},
        equipment={11: EquipmentRule(16, 1, 999, -1)},
    )
    parsers = {
        "item_combine": parse_item_combine,
        "meridians": global_meridians.parse_profile,
        "sacred_books": parse_sacred_books,
        "craft": parse_craft,
        "constellation": Constellation.parse,
        "starplate": Starplate.parse,
        "card_formations": lambda raw, _: CardFormation.parse(raw),
        "eidolon_missions": lambda raw, _: global_eidolons.parse(raw, {1}),
        "fate_charms": CharmProfile.parse,
        "guild_training": lambda raw, _: parse_training(raw),
        "talismans": lambda raw, bag: global_talismans.parse_profile(raw, bag, 1),
        "artifacts": ArtifactPack.parse,
    }
    target = tmp_path / "skills.toml"
    model = Settings.model_validate({"scenario": {"profiles": SKILLS}})
    ConfigFiles.create(target, model)
    loaded = ConfigFiles.load([target]).model.scenario.profiles.model_dump(exclude_none=True)
    assert loaded == SKILLS
    for key, parse in parsers.items():
        assert parse(loaded[key], bag) == parse(SKILLS[key], bag)
