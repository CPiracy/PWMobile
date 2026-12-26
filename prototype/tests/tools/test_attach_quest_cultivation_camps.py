"""Keep both promotion paths intact without allowing a rival rank to count."""

from pathlib import Path

import pytest
from attach_quest_cultivation_camps import CampPlan, follow_paths, verify_step, widen_trial

from pwm.config.base import read_profile_document


@pytest.fixture
def plan():
    """Load both operator-owned courts."""
    path = Path(__file__).resolve().parents[2] / "config/acceptance/quest-cultivation-camps.toml"
    return CampPlan.model_validate(read_profile_document(path))


@pytest.mark.parametrize("error", ["repeat_trial", "cycle", "foreign", "client", "depth", None])
def test_each_primary_link_selects_its_own_trial_and_rank_report(plan, error):
    """Stop when a single edge changes, leaving side branches for their own quests."""
    links = {
        2250: (False, {"NextMisID0": 2237, "NextMisID1": 298}, (1, 13)),
        2237: (False, {"NextMisID0": 2252}, (1, 3)),
        2252: (False, {}, (1, 13)),
        2251: (False, {"NextMisID0": 2244}, (1, 13)),
        2244: (False, {"NextMisID0": 2253}, (1, 3)),
        2253: (False, {}, (1, 13)),
    }
    plan.depth = 2 if error == "depth" else 1
    if error == "repeat_trial":
        links[2251][1]["NextMisID0"] = 2237
    if error == "cycle":
        links[2244][1]["NextMisID0"] = 2251
    if error == "foreign":
        links[2244][1]["NextMisID0"] = 2999
    if error == "client":
        links[2253] = (True, {}, (1, 13))
    if error:
        with pytest.raises(ValueError):
            follow_paths(plan, links)
    else:
        assert follow_paths(plan, links) == {0: [(2250, 2237, 2252)], 1: [(2251, 2244, 2253)]}


@pytest.mark.parametrize("error", ["other_camp", "skipped_rank", "wrong_threshold", "wrong_title", "wrong_trial", None])
def test_consistent_promotion_evidence_is_required(error):
    """Distinguish two otherwise equivalent thresholds by the played trial and camp."""
    proof = {"status": "ready", "rank_id": 9, "camp": 0, "min_level": 81, "parent": 2237}
    rank = {"m_LevelLimit": 79, "m_Camp": 0, "m_UnlockTitleId": 159}
    ranks = {7: {"m_NextXiuZhenLevel": [9, -1]}, 9: rank}
    trial = {"m_LowLevel": 79, "m_PreMisIDOr": [2250], "m_Camp": 0}
    report = {"m_LowLevel": 79, "m_PreMisIDOr": [2237]}
    if error == "other_camp":
        rank["m_Camp"] = 1
    if error == "skipped_rank":
        ranks[7]["m_NextXiuZhenLevel"] = [11, -1]
    if error == "wrong_threshold":
        trial["m_LowLevel"] = 75
    if error == "wrong_title":
        rank["m_UnlockTitleId"] = 160
    if error == "wrong_trial":
        proof["parent"] = 2244
    args = ((2250, 2237, 2252), 0, 7, proof, ranks, trial, report, {"title_id": 159})
    if error:
        with pytest.raises(ValueError):
            verify_step(*args)
    else:
        assert verify_step(*args) == 79


def test_new_report_is_not_added_to_the_legacy_battle_permits(plan):
    """Preserve both older admissions when the choice layer already added its outcome."""
    battle = {"scene_class": 394, "professions": list(range(15)), "defeat_targets": [1001]}
    row = {"scene_class": 91, "prerequisite_any_of": [183, 1986, 2251], "action": {"copy_scene": battle}}
    legacy = widen_trial(row, 2251, plan.paths[1], list(range(15)))
    assert legacy == {"prerequisite_id": 183, "alternative_ids": [1986], "professions": [0, 1, 6, 14]}
    assert row["prerequisite_any_of"] == [183, 1986, 2251]
