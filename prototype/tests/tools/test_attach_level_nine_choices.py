"""Check that the level-nine extension preserves historic dialogue routes."""

from copy import deepcopy

import pytest
import tomlkit
from attach_level_nine_choices import Pack, attach_choices

CONTACT = {"data_id": 5657, "position": [120.0, 299.0, 72.0], "radius": 0.8}
LEGACY_CONTACT = {"data_id": 6387, "position": [108.0, 299.0, 43.0], "radius": 0.8}


@pytest.fixture
def worlds():
    """Model the first-rank route and a legacy successor without a predecessor."""
    null = {"json_null": True}
    quests = [
        {"mission_id": 1959, "scene_class": 11, "action": {"refine_gear": {"level": 1}}},
        {"mission_id": 2000, "scene_class": 11, "action": {"speak": True}},
        {
            "mission_id": 2346,
            "scene_class": 11,
            "access": {"professions": [4], "any_of": [1959]},
            "action": {"position": [120.0, 299.0, 80.0], "radius": 0.5},
            "experience": 250,
        },
        {
            "mission_id": 2347,
            "scene_class": 11,
            "access": {"professions": [4], "any_of": [1959], "all_of": [2346]},
            "action": {"item_operation": {"kind": "pickup"}},
            "experience": 650,
        },
        {
            "mission_id": 2001,
            "scene_class": 11,
            "prerequisite_id": 2000,
            "access": {"professions": [4], "all_of": [2347, 1959], "excluded": [2009]},
            "action": {"position": [130.0, 299.0, 72.0], "radius": 0.6, "requires_interaction": True},
            "experience": 630,
        },
        {
            "mission_id": 2002,
            "scene_class": 11,
            "prerequisite_id": 2001,
            "access": {"professions": [4], "all_of": [2001, 1959], "excluded": [2010]},
            "action": {"copy_scene": {"professions": [4], "defeat_targets": [53604004]}},
            "experience": 1500,
        },
        *(
            {
                "mission_id": mission,
                "scene_class": 11,
                "prerequisite_id": prerequisite,
                "npc": LEGACY_CONTACT,
                "turn_in_npc": CONTACT,
                "action": {"speak": True},
                "experience": 2,
                "silver": 3,
            }
            for mission, prerequisite in ((707, 700), (708, null))
        ),
    ]
    doc = tomlkit.document()
    doc["quest"] = quests
    return doc


@pytest.fixture
def policy():
    """Configure one new choice and its existing race campaign."""
    return {
        "minimum_level": 9,
        "experience": 206,
        "silver": 140,
        "left_deltas": [0, 0, 0, 3, 0, 0],
        "right_deltas": [3, 0, 0, 0, 0, 0],
        "preserve_legacy_heirs": True,
        "choices": [{"mission": 706, "profession": 7, "refinement": 1959, "left": 707, "right": 708}],
        "career": {
            "scout": 2346,
            "pickup": 2347,
            "routes": [{"refinement": 1959, "delivery": 2000, "survey": 2001, "trial": 2002, "pilot_profession": 4}],
        },
    }


def test_level_nine_choice_keeps_legacy_heirs_and_extends_the_complete_career(worlds, policy):
    """Add the menu and its career gates without replacing the recipients or payouts."""
    old = {row["mission_id"]: row for row in worlds["quest"].unwrap()}
    assert attach_choices(worlds, Pack.model_validate(policy)) == [706]
    quests = {row["mission_id"]: row for row in worlds["quest"].unwrap()}
    assert quests[706] == {
        "mission_id": 706,
        "scene_class": 11,
        "npc": CONTACT,
        "prerequisite_id": 1959,
        "access": {"min_level": 9, "professions": [7]},
        "action": {
            "choose_branch": {
                "left_mission_id": 707,
                "right_mission_id": 708,
                "left_deltas": [0, 0, 0, 3, 0, 0],
                "right_deltas": [3, 0, 0, 0, 0, 0],
            }
        },
        "experience": 206,
        "silver": 140,
    }
    for key in (707, 708):
        assert quests.pop(key) == old.pop(key) | {"choice_prerequisite": 706, "choice_alternative": True}
    for key in (2346, 2347, 2001, 2002):
        widened = deepcopy(old.pop(key))
        widened["access"]["professions"] = [4, 7]
        if key == 2002:
            widened["action"]["copy_scene"]["professions"] = [4, 7]
        assert quests.pop(key) == widened
    quests.pop(706)
    assert quests == old


@pytest.mark.parametrize("invalid", ["split_contacts", "missing_delivery", "already_assigned", "duplicate_successor"])
def test_level_nine_choice_rejects_an_invalid_batch_without_editing_world(worlds, policy, invalid):
    """Refuse ambiguous contacts, missing career stages and redefined heirs."""
    rows = {row["mission_id"]: row for row in worlds["quest"]}
    if invalid == "split_contacts":
        rows[708]["turn_in_npc"] = LEGACY_CONTACT
    elif invalid == "missing_delivery":
        policy["career"]["routes"][0]["delivery"] = 2016
    elif invalid == "already_assigned":
        rows[708].update(choice_prerequisite=951, choice_alternative=True)
    else:
        policy["choices"].append({"mission": 144, "profession": 12, "refinement": 1959, "left": 145, "right": 708})
    before = worlds["quest"].unwrap()
    with pytest.raises(ValueError):
        attach_choices(worlds, Pack.model_validate(policy))
    assert worlds["quest"].unwrap() == before
