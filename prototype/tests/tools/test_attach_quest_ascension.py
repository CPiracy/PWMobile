"""Verify that the ascension reports use raw thresholds and preserve the gates."""

import pytest
from attach_quest_ascension import ReadinessReport, build_milestones, insert_readiness
from attach_quest_dialogues import toml_values

from pwm.config.quests import Quest
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize("mentor_scene, gate_scene", [(11, 11), (11, 6)])
def test_bridge_and_reports_chain_without_ignoring_the_map(mentor_scene, gate_scene):
    """Queue compatible reports and retain a manual reception across maps."""
    guide = {"data_id": 5657, "position": [1, 2, 3], "radius": 0.8}
    bridge = {"mission_id": 8146, "scene_class": gate_scene}

    first, later = build_milestones(
        [bridge], [849, 850], {849: 265, 850: 270}, mentor_scene, guide, {849: {}, 850: {"silver": 17}}
    )

    assert first["prerequisite_id"] == 8146
    assert first["action"] == {"reach_level": 265}
    assert first["npc"] == (None if gate_scene == mentor_scene else guide)
    assert bridge.get("auto_accept_next") == (849 if gate_scene == mentor_scene else None)
    assert first["auto_accept_next"] == 850
    assert later["personal_level_report"] is True
    assert later["action"] == {"reach_level": 270}
    assert later["silver"] == 17


@pytest.mark.parametrize("problem", [None, "parent", "successor", "boundary", "rewired", "automatic", "client"])
def test_readiness_splices_only_the_verified_source_edge(problem):
    """Keep both ends of a verified wait and refuse to replace another rule.

    Args:
        problem: Optional disagreement between source, policy and the installed profile.
    """
    contact = {"data_id": 282, "position": [1, 2, 3], "radius": 0.8}
    parent = {"mission_id": 51, "scene_class": 7, "npc": contact, "action": {"speak": True}}
    child = dict(parent, mission_id=53, prerequisite_id=51, silver=8)
    rows = [parent, child]
    wait = ReadinessReport(mission_id=52, predecessor=51, successor=53, boundary=20)
    links = {51: (False, {"NextMisID0": 52}, (2, 3)), 52: (False, {"NextMisID0": 53}, (2, 3))}
    gates = {"20": 73}
    if problem == "parent":
        links[51][1]["NextMisID0"] = 49
    elif problem == "successor":
        links[52][1]["NextMisID0"] = 54
    elif problem == "boundary":
        gates = {"21": 73}
    elif problem == "rewired":
        child["prerequisite_id"] = 42
    elif problem == "automatic":
        parent["auto_accept_next"] = 53
    elif problem == "client":
        links[52] = (True, links[52][1], (2, 3))
    if problem:
        old = [row.copy() for row in rows]
        with pytest.raises(ValueError):
            insert_readiness(rows, wait, links, gates)
        assert rows == old
        return
    insert_readiness(rows, wait, links, gates)
    for row in rows:
        Quest.model_validate(toml_values(row))
    loaded = parse_missions(rows)
    assert tuple(loaded) == (51, 52, 53)
    assert loaded[51].auto_accept_next == 52
    assert loaded[52].ready_for_ascension == 20
    assert loaded[52].personal_level_report and loaded[52].excluded_missions == (53,)
    assert not loaded[52].experience and not loaded[52].silver
    assert loaded[53].prerequisites == (52,) and loaded[53].legacy_predecessor_id == 51
    assert loaded[53].silver == 8
    with pytest.raises(ValueError):
        insert_readiness(rows, wait, links, gates)
    assert len(rows) == 3


@pytest.mark.parametrize("problem", ["boolean", "parent", "exclusion", "scene", "different_report"])
def test_legacy_admission_requires_a_matching_inserted_wait(problem):
    """Reject legacy shortcuts that do not describe the original route.

    Args:
        problem: Invalid link or report deliberately mixed into the profile.
    """
    contact = {"data_id": 282, "position": [1, 2, 3], "radius": 0.8}
    parent = dict(mission_id=51, scene_class=7, npc=contact, action={"speak": True}, auto_accept_next=52)
    report = dict(
        mission_id=52,
        scene_class=7,
        npc=None,
        prerequisite_id=51,
        excluded_missions=[53],
        action={"ready_for_ascension": 20},
        personal_level_report=True,
    )
    child = dict(parent, mission_id=53, prerequisite_id=52, legacy_predecessor_id=51)
    del child["auto_accept_next"]
    if problem == "boolean":
        child["legacy_predecessor_id"] = True
    elif problem == "parent":
        child["legacy_predecessor_id"] = 52
    elif problem == "exclusion":
        del report["excluded_missions"]
    elif problem == "scene":
        child["scene_class"] = 8
    elif problem == "different_report":
        report["action"] = {"reach_level": 20}
        del report["excluded_missions"]
    with pytest.raises(ValueError, match="legacy"):
        parse_missions([parent, report, child])
