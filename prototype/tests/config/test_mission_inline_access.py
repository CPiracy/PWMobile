"""Pass authored inline quest admission through to the native mission profile."""

import pytest

from pwm.config.quests import Quest
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize(
    ("access", "valid"),
    [
        ({"professions": [12], "min_level": 4}, True),
        ({"professions": []}, False),
        ({"any_of": [141]}, False),
        ({"race": 0}, False),
    ],
)
def test_inline_quest_access_matches_native_admission(access, valid):
    """Keep authored admission strict through inline world configuration.

    Args:
        access: Supplied profession, level or mission-history condition.
        valid: Whether the native access rules admit the definition.
    """
    row = {
        "scene_class": 11,
        "mission_id": 141,
        "npc": {"position": [1.0, 0.0, 0.0], "radius": 0.8, "data_id": 5657},
        "action": {"position": [8.0, 0.0, 0.0], "radius": 0.6, "requires_interaction": True},
        "access": access,
    }
    if not valid:
        with pytest.raises(ValueError):
            Quest.model_validate(row)
        return
    fields = Quest.model_validate(row).model_dump(exclude_none=True)
    assert fields["access"] == access
    parsed = parse_missions([fields])[141].access
    assert (parsed.professions, parsed.min_level) == ((12,), 4)
