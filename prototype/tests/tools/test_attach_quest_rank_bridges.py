"""Validate authored bridges to already earned titles."""

from types import SimpleNamespace

import pytest
from attach_quest_rank_bridges import resolve_bridge


@pytest.mark.parametrize("error", ["returned", "duplicate", "other_city", "mismatch", "unearned", "sibling", None])
def test_bridge_is_limited_to_a_proven_home_trial_with_an_absent_catalog_link(error):
    """Stop when a native parent comes back or the previous rank does not match."""
    binding = {"mission_id": 2212, "missing_parent": 2211, "after": 5635}
    links = {2212: (False, {}, (1, 5))}
    admission = {"m_LowLevel": 9, "m_PreMisIDOr": [2211, -1]}
    proof = SimpleNamespace(
        scene_class=592,
        reach_cultivation=11,
        cultivation_trial_id=5639,
        access=SimpleNamespace(professions=(9, 10, 11, 13)),
        title_id=None,
    )
    rank = {
        "level": 11,
        "trial_missions": [5639],
        "public_trials": [
            {"mission_id": 5639, "professions": [9, 10, 11, 13], "min_role_level": 3},
        ],
    }
    title = {"title_id": 151}
    if error == "returned":
        links[2211] = (False, {}, (1, 1))
    if error == "duplicate":
        proof.title_id = 151
    if error == "other_city":
        proof.scene_class = 11
    if error == "mismatch":
        rank["level"] = 21
    if error == "unearned":
        rank["public_trials"] = []
    if error == "sibling":
        admission["m_PreMisIDOr"][1] = 721
    args = (binding, links, admission, proof, rank, 592, [9, 10, 11, 13], title)
    if error:
        with pytest.raises(ValueError):
            resolve_bridge(*args)
    else:
        row = resolve_bridge(*args)
        assert row["action"] == {"reach_cultivation": 11, "cultivation_trial_id": 5639}
        assert row["access"] == {"min_level": 9, "professions": [9, 10, 11, 13]}
        assert row["prerequisite_id"] == 5635 and row["title_id"] == 151
