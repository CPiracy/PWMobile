"""Check composition boundaries for independently authored quest routes."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from attach_quest_route_cases import authored_missions, prepare_scenes, route_awards

from pwm.config.base import read_profile_document


def test_new_public_maps_keep_the_checked_entry_as_a_recovery_fallback():
    """Keep the corrected entry when SceneClass Safe cannot return a character to public terrain."""
    profiles = {"scene": {"class_id": 11}, "extra_scene": []}
    field = {"class_id": 1305, "spawn": [101.84, 300.0, 88.82]}
    public = {1305: {"Type": "0", "CopySceneID": "0"}}
    ground = Mock()
    ground.resolve_entry.return_value = (101.84, 299.55, 88.82)
    with (
        patch("attach_quest_route_cases.localized_rows", return_value=public),
        patch("attach_quest_route_cases.mounted_ground", return_value=(Path("field.poles"), ground)),
    ):
        prepare_scenes(Path("."), profiles, {}, {"public_maps": [field]})
    (scene,) = profiles["extra_scene"]
    assert scene["safe_point_fallback"] == scene["spawn"] == [101.84, 299.55, 88.82]
    assert field["spawn"][1] == 300.0


@pytest.mark.parametrize(
    ("limit", "access", "parent", "allowed"),
    [
        ({}, None, None, True),
        ({"PreMisIDOr": [11], "LowLevel": 38}, {"min_level": 38}, 11, True),
        ({"PreMisIDOr": [11], "LowLevel": 38}, {"min_level": 37}, 11, False),
        ({"PreMisIDOr": [11]}, None, 10, False),
        ({"PreMisIDOr": [11], "TimeLimit": 30}, None, 11, False),
    ],
)
def test_admission_matches_checked_native_fields(limit, access, parent, allowed):
    """Stop when the mission deck weakens an authored native requirement."""
    quest = {"mission_id": 12, "scene_class": 91, "npc": {"json_null": True}, "action": {"speak": True}}
    if access is not None:
        quest["access"] = access
    quest["prerequisite_id"] = parent
    reference = {12: {"LimitID": "1", "BonusID": "1"}}
    links = {12: (False, {}, (4, 3))}
    bonus = {
        "m_ChoosedID": 0,
        "m_GoldIssueRandomId": 0,
        "m_ProItemID": [],
        "m_ProNum": [],
        "m_ItemID": [],
        "m_ItemNum": [],
        "m_ToolID": [],
        "m_ToolNum": [],
        "m_Exp": 0,
        "m_Money": 0,
    }
    tables = {"MisLimit": {1: {}}, "MisBonus": {1: bonus}}
    if not allowed:
        with pytest.raises(ValueError, match="native admission"):
            authored_missions([quest], reference, links, tables, {1: limit})
    else:
        (row,) = authored_missions([quest], reference, links, tables, {1: limit})
        assert row["prerequisite_id"] == parent
        assert row.get("access") == access


def test_conditional_reward_uses_only_fixed_channels():
    """Exclude class and selection items from the fixed authored payout."""
    row = {
        "m_ChoosedID": 3,
        "m_GoldIssueRandomId": 0,
        "m_ProItemID": [14],
        "m_ProNum": [1],
        "m_ItemID": [15],
        "m_ItemNum": [2],
        "m_ToolID": [],
        "m_ToolNum": [],
        "m_Exp": -1,
        "m_Money": 9,
    }
    with pytest.raises(ValueError, match="conditional rewards"):
        route_awards(1, row, False)
    assert route_awards(1, row, True) == {"silver": 9, "items": [{"item_id": 15, "quantity": 2}]}


@pytest.mark.parametrize(
    ("key", "prior"),
    [
        (2711, None),
        (2712, 2711),
        (2793, None),
        (2794, 2793),
        (2795, 2794),
        (2997, 2996),
        (2998, 2997),
        (2999, 2998),
        (3221, 3220),
        (3264, 3263),
        (3265, 3264),
        (3266, 3265),
        (3403, 3402),
        (3404, 3403),
        (3405, 3404),
        (4251, 4250),
        (4345, 4344),
        (4799, 4798),
    ],
)
def test_f3_all_authored_objectives_have_explicit_admission(key, prior):
    """Check all eighteen additions by ID against the expected predecessor."""
    deck = read_profile_document(Path(__file__).resolve().parents[2] / "config/acceptance/quest-route-cases.toml")
    authored = {row["mission_id"]: row for row in deck["missions"]}
    assert len(authored) == len(deck["missions"]) == 18
    assert authored[key]["prerequisite_id"] == (prior if prior is not None else {"json_null": True})
    assert authored[key]["action"]
    assert deck["flight_passages"][0]["mission_id"] == 3278
