"""Keep authored encounters connected to the catalog and to the player's prior work."""

from pathlib import Path

import pytest
from attach_quest_encounter_episodes import EncounterPack, enemy_models, resolve_permits

from pwm.config.base import read_profile_document

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-encounter-episodes.toml"


@pytest.fixture
def episodes():
    """Index the production policy once per example."""
    pack = EncounterPack.model_validate(read_profile_document(PACK))
    return {entry.id: entry for entry in pack.episodes}


@pytest.mark.parametrize(
    ("key", "model", "total", "expected"),
    [
        (649, 6320, 3, (6320, 6320, 6320)),
        (297, 15221, 1, (15221,)),
        (2378, 99999, 8, (6352, 6352, 6352, 6353, 6353, 6353, 6354, 6354)),
        (2378, 99999, 9, None),
        (2378, 6353, 8, None),
        (649, 6320, 4, None),
        (649, 99999, 3, None),
        (556, None, 1, (6102, 6106, 6106)),
        (2989, None, 1, (8074,)),
    ],
)
def test_checked_population_preserves_the_actual_model_and_counter(episodes, key, model, total, expected):
    """Use a local creature set only for a placeholder or an independently authored group."""
    if expected is None:
        with pytest.raises(ValueError):
            enemy_models(episodes[key], model, total)
    else:
        assert enemy_models(episodes[key], model, total) == expected


@pytest.mark.parametrize("error", ["foreign", "cycle", "unknown", "negative", "and", None])
def test_predecessor_collapse_preserves_both_admissions_and_the_higher_level(error):
    """Follow client-only segments, retaining every server result and the hardest level."""
    links = {582: (False, {}, (2, 1)), 649: (False, {}, (2, 2)), 700: (True, {}, (2, 2))}
    limits = {
        556: {"m_PreMisIDOr": [582, 700, -1], "m_LowLevel": 1},
        700: {"m_PreMisIDOr": [649], "m_LowLevel": 38},
    }
    installed = {582, 649}
    if error == "foreign":
        installed.remove(649)
    if error == "cycle":
        limits[700]["m_PreMisIDOr"] = [700]
    if error == "unknown":
        limits[700]["m_PreMisIDOr"] = [1000]
    if error == "negative":
        limits[556]["m_PreMisIDNot"] = [99]
    if error == "and":
        limits[700]["m_PreMisIDAnd"] = [99]
    if error:
        with pytest.raises(ValueError):
            resolve_permits(556, links, limits, installed)
    else:
        assert resolve_permits(556, links, limits, installed) == ([582, 649], 38)


def test_an_intro_with_no_server_predecessor_still_requires_its_level():
    """Do not invent client receipts for a level-gated local introduction."""
    links = {2910: (True, {}, (4, 1)), 2911: (True, {}, (4, 1)), 2912: (True, {}, (4, 1))}
    limits = {key: {"m_PreMisIDOr": [key - 1]} for key in range(2911, 2914)}
    limits[2910] = {"m_LowLevel": 38}
    assert resolve_permits(2913, links, limits, set()) == ([], 38)
