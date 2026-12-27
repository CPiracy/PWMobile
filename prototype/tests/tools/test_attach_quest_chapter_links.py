"""Exercise chapter repairs on current and previously earned local routes."""

from dataclasses import replace

import pytest
from attach_quest_chapter_links import Chapter, apply_links, source_parent

from pwm.config.scenario import decode_nulls
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_missions import parse_missions


def graph():
    """Model the final battle, an explanation and a delivery."""
    return {
        11: (False, {"NextMisID0": 12}, (12, 4)),
        12: (False, {"NextMisID0": 13}, (12, 3)),
        13: (False, {}, (12, 5)),
    }


@pytest.mark.parametrize("parent", [11, 12])
def test_predecessor_requires_reciprocal_single_links(parent):
    """Match the current numeric graph without hardcoding the preceding identifier."""
    limit = {"m_PreMisIDOr": [parent, -1], "m_LowLevel": 509}
    assert source_parent(parent + 1, graph(), limit) == parent


@pytest.mark.parametrize(
    "problem",
    [
        "client",
        "client_parent",
        "absent",
        "branch",
        "wrong",
        "unknown",
        "and",
        "not",
        "multiple",
        "recurring",
        "profession",
        "cycle",
    ],
)
def test_changed_release_requires_review(problem):
    """Reject alternate, missing, ambiguous or stronger source requirements."""
    links = graph()
    limit = {"m_PreMisIDOr": [11, -1], "m_LowLevel": 509}
    if problem == "client":
        links[12] = (True, {}, (12, 3))
    elif problem == "client_parent":
        links[11] = (True, {"NextMisID0": 12}, (12, 4))
    elif problem == "absent":
        links[11][1].clear()
    elif problem == "branch":
        links[11][1]["NextMisID1"] = 13
    elif problem == "wrong":
        links[11][1]["NextMisID0"] = 13
    elif problem == "unknown":
        del links[11]
    elif problem in ("and", "not"):
        limit["m_PreMisID" + problem.capitalize()] = [9, -1]
    elif problem == "multiple":
        limit["m_PreMisIDOr"] = [11, 10]
    elif problem == "recurring":
        limit["m_IsLoop"] = 1
    elif problem == "profession":
        limit["m_ProfessionID"] = 0
    else:
        limit["m_PreMisIDOr"] = [12]
        links[12][1]["NextMisID0"] = 12
    with pytest.raises(ValueError):
        source_parent(12, links, limit)


def chapter():
    """Return one local receipt with the delivery ordered before the explanation."""
    return {
        key: {
            "mission_id": key,
            "scene_class": 7,
            "npc": {"data_id": 45, "position": [1, 0, 3], "radius": 0.8},
            "action": {"speak": True},
            "experience": key,
            "silver": key,
            "prerequisite_id": parent,
        }
        for key, parent in ((9, None), (11, None), (13, 9), (12, 13))
    }


def test_reverse_pair_has_an_earned_entry_in_both_directions():
    """Allow both receipt orders without an open root, free reward or extra gate."""
    rows = chapter()
    before = parse_missions(list(rows.values()))
    policy = [Chapter(id=12, previous=13), Chapter(id=13, previous=9)]
    updated = apply_links(rows, before, policy, {12: 11, 13: 12})
    assert parse_missions(decode_nulls(list(rows.values()))) == before | updated
    assert set(updated) == {12, 13}
    assert updated[12] == replace(before[12], prerequisite_id=None, prerequisite_any_of=(13, 11))
    delivery = updated[13]
    assert replace(delivery, prerequisite_id=9, access=None) == before[13]
    assert delivery.prerequisites == ()
    for parent in (9, 12):
        for stage in (None, ACCEPTED, COMPLETED, TURNED_IN):
            reasons = delivery.access.reasons({"level": 1}, {parent: stage})
            assert reasons == (() if stage == TURNED_IN else ("any_of",))


@pytest.mark.parametrize("problem", ["stale", "missing", "overlaid", "duplicate", "existing", "excluded"])
def test_profile_drift_does_not_change_the_input(problem):
    """Do not partly update a pack when one chapter can no longer be repaired."""
    rows = chapter()
    before = parse_missions(list(rows.values()))
    policy = [Chapter(id=12, previous=13), Chapter(id=13, previous=9)]
    parents = {12: 11, 13: 12}
    if problem == "stale":
        policy[-1] = Chapter(id=13, previous=11)
    elif problem == "missing":
        parents[13] = 88
    elif problem == "overlaid":
        del rows[13]
    elif problem == "duplicate":
        policy.append(policy[0])
    elif problem == "existing":
        parents[13] = 9
    else:
        before[13] = replace(before[13], excluded_missions=(12,))
    with pytest.raises(ValueError):
        apply_links(rows, before, policy, parents)
    assert rows[12]["prerequisite_id"] == 13
