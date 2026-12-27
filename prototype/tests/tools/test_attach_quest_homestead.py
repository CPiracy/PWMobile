"""Preserve local trial rules while broadening admission to mounted professions."""

from copy import deepcopy

import pytest
from attach_quest_homestead import broaden_trial, verify_trial_patch

from pwm.game.global_missions import parse_mission


@pytest.fixture
def local_trial():
    """Represent the existing two-target trial before Home restored its predecessor."""
    return {
        "mission_id": 5577,
        "prerequisite_id": 5576,
        "scene_class": 11,
        "npc": {"position": [120.64, 299.48, 72.14], "radius": 0.8, "data_id": 5657},
        "experience": 10,
        "silver": 16,
        "action": {
            "copy_scene": {
                "min_level": 1,
                "professions": [4, 5, 7, 12],
                "scene_class": 188,
                "excluded_missions": [],
                "defeat_targets": [53611154, 53611155],
            },
        },
    }


def test_home_trial_admits_all_installed_professions_without_rewriting_payout(local_trial):
    """Keep the original input and parsed settlement rule unchanged across a repeat repair."""
    professions = list(range(15))
    original = deepcopy(local_trial)
    updated = broaden_trial(local_trial, professions)
    assert local_trial == original
    assert broaden_trial(updated, professions) == updated
    before, after = (parse_mission(row, None) for row in (original, updated))
    verify_trial_patch(before, after, professions)
    assert after.copy_scene.allowed_professions == tuple(professions)


@pytest.mark.parametrize("field,value", [("prerequisite_id", 5559), ("mission_id", 5578)])
def test_home_trial_rejects_an_unrelated_local_rule(local_trial, field, value):
    """Keep an unintended or custom profile out of the one-field migration."""
    with pytest.raises(ValueError, match="Unexpected local Homestead trial rule"):
        broaden_trial(local_trial | {field: value}, list(range(15)))
