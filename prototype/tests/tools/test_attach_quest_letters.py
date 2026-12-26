"""Exercise authored letter routes with numeric evidence from a miniature chapter."""

import pytest
from attach_quest_letters import Letter, resolve_route


def links():
    """Model the merchant's tutorial and two later letters."""
    return {
        40: (False, {"NextMisID0": 41}, (12, 5)),
        41: (True, {"NextMisID0": 42, "NextMisID1": 44}, (12, 13)),
        42: (False, {"NextMisID0": 43}, (12, 3)),
        43: (False, {}, (12, 5)),
        44: (False, {"NextMisID0": 45}, (12, 3)),
        45: (False, {}, (12, 5)),
    }


@pytest.mark.parametrize("key", [42, 44])
def test_letter_uses_earned_meeting_and_installed_chapter(key):
    """Keep distinct branches and prefer a real receipt to a tutorial checkpoint."""
    letter = Letter(id=key, after=40, tutorials=[41])
    limit = {"m_PreMisIDOr": [41, -1], "m_LowLevel": 121}
    assert resolve_route(letter, links(), limit, {40, 43, 45}) == ({"min_level": 121, "all_of": [40]}, key + 1)


@pytest.mark.parametrize(
    "problem",
    [
        "absent",
        "wrong_parent",
        "mixed",
        "extra",
        "loop",
        "wrong_goal",
        "missing_child",
        "server_tutorial",
        "gap",
        "unapproved",
    ],
)
def test_letter_does_not_skip_gameplay_or_invent_access(problem):
    """Reject missing gameplay evidence, repeatable pools and conflicting gates."""
    letter = Letter(id=42, after=40, tutorials=[41])
    graph = links()
    limit = {"m_PreMisIDOr": [41], "m_LowLevel": 121}
    installed = {40, 43}
    if problem == "absent":
        installed.remove(40)
    elif problem == "wrong_parent":
        limit["m_PreMisIDOr"] = [40]
    elif problem == "mixed":
        limit["m_PreMisIDAnd"] = [37]
    elif problem == "extra":
        limit["m_PreMisIDNot"] = [38]
    elif problem == "loop":
        limit["m_IsLoop"] = 1
    elif problem == "wrong_goal":
        graph[42] = (False, {"NextMisID0": 43}, (12, 5))
    elif problem == "missing_child":
        installed.remove(43)
    elif problem == "server_tutorial":
        graph[41] = (False, {"NextMisID0": 42}, (12, 13))
    elif problem == "gap":
        graph[41] = (True, {"NextMisID0": 44}, (12, 13))
    else:
        letter = Letter(id=42)
    with pytest.raises(ValueError):
        resolve_route(letter, graph, limit, installed)


def test_gift_leads_through_only_the_authorized_client_tutorial():
    """Match the exact nonpaying tutorial that follows an item gift."""
    graph = links()
    graph[40] = (False, {"NextMisID0": 41}, (12, 3))
    graph[41] = (True, {"NextMisID0": 43}, (12, 13))
    assert resolve_route(
        Letter(id=40, before_chapter=[41]), graph, {"m_LowLevel": 199, "m_PreMisIDOr": [-1]}, {43}
    ) == (
        {"min_level": 199},
        43,
    )
