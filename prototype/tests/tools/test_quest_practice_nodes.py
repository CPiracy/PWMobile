"""Keep the mounted breakthrough path when attaching level-nine campaign reports."""

import json
from pathlib import Path

import pytest
import tomlkit
from prepare_quest_level_nine import Pilot, build_practice
from restore_practice_ranks import restore

from pwm.config.base import read_profile_document

ROOT = Path(__file__).resolve().parents[3]
POLICY = Pilot.model_validate(read_profile_document(ROOT / "prototype/config/acceptance/quest-level-nine-pilot.toml"))
INSPIRED = read_profile_document(ROOT / "experiments/progression_profiles/global-17990-inspired-blademaster.json")
LATE = {
    "node_id": 5197,
    "profession": 4,
    "min_level": 179,
    "ranks": [{"silver_cost": 1}, {"silver_cost": 1}],
    "breakthrough": {
        "stage": 19,
        "pill_id": 2075,
        "required_mission": 4212,
        "native": True,
        "chance_per_pill": 100,
        "candidate_node_ids": [5197],
    },
}


@pytest.mark.parametrize("linked", [True, False], ids=["external", "inline"])
def test_new_report_replaces_only_the_intro_gate(tmp_path, linked):
    """Preserve existing rank prices and receipts when adding the three starter routes.

    Args:
        tmp_path: Isolated directory for the operator-owned rank list.
        linked: Select a referenced JSON list or its decoded TOML counterpart.
    """
    nodes = [*INSPIRED, LATE]
    source = tmp_path / "practice.json"
    source.write_text(json.dumps(nodes), encoding="utf-8-sig")
    assembled = build_practice(POLICY, source if linked else tomlkit.item(nodes))
    by_id = {node["node_id"]: node for node in assembled}
    assert len(assembled) == len(by_id) == 10
    assert [by_id[key]["mission_id"] for key in (1020, 3020, 5020)] == [2270, 2272, 2274]
    assert by_id[5020] == dict(INSPIRED[0], mission_id=2274)
    assert [by_id[key] for key in (5021, 5022, 5197)] == nodes[1:]
    assert build_practice(POLICY, assembled, source) == assembled
    assert read_profile_document(source) == nodes


@pytest.mark.parametrize(
    "invalid",
    [
        [LATE, LATE],
        [dict(INSPIRED[0], mission_id=1234)],
        [dict(INSPIRED[0], profession=2)],
        [dict(INSPIRED[0], silver_cost=0)],
        {"xiu_zhen": {"role_id": 1, "level": 11}, "nodes": [LATE]},
        [{"node_id": True}],
    ],
)
def test_conflicting_practice_data_does_not_replace_the_profile(invalid):
    """Reject duplicate nodes or edits outside the named admission change.

    Args:
        invalid: Source rows conflicting with an authored route or each other.
    """
    before = json.dumps(invalid)
    with pytest.raises(ValueError, match="practice node|validation error"):
        build_practice(POLICY, invalid)
    assert json.dumps(invalid) == before


def test_restore_preserves_unrelated_world_data_and_refuses_overwrite(tmp_path):
    """Recover a previously assembled world without touching the map or quests.

    Args:
        tmp_path: Isolated directory for two original files and the new profile.
    """
    earlier = tmp_path / "nodes.json"
    earlier.write_text(json.dumps([*INSPIRED, LATE]), encoding="utf-8")
    world = tmp_path / "world.toml"
    result = tmp_path / "candidate.toml"
    profiles = {"practice": build_practice(POLICY), "bag": "bag.toml", "quest": [{"mission_id": 4212}]}
    original = {"scenario": {"profiles": profiles}, "game": {"breakthrough_bonus": 0.5}}
    world.write_text(tomlkit.dumps(original), encoding="utf-8")
    assert restore(world, earlier, POLICY, result) == 1
    recovered = read_profile_document(result)
    assert recovered["scenario"]["profiles"]["practice"].pop() == LATE
    assert recovered == original == read_profile_document(world)
    with pytest.raises(FileExistsError):
        restore(world, earlier, POLICY, result)
    with pytest.raises(ValueError, match="sibling"):
        restore(world, earlier, POLICY, tmp_path / "elsewhere" / "world.toml")
    assert read_profile_document(result)["scenario"]["profiles"]["practice"][-1] == LATE


def test_restore_cannot_introduce_a_missing_campaign(tmp_path):
    """Require the starter routes to be present in the selected assembled world.

    Args:
        tmp_path: Isolated test directory with a partial profile.
    """
    world = tmp_path / "partial.toml"
    world.write_text(tomlkit.dumps({"scenario": {"profiles": {"practice": INSPIRED}}}), encoding="utf-8")
    result = tmp_path / "candidate.toml"
    with pytest.raises(ValueError, match="starter"):
        restore(world, ROOT / "experiments/progression_profiles/global-17990-inspired-blademaster.json", POLICY, result)
    assert not result.exists()
