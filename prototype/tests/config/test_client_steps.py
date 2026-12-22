"""Opt-in local links through client-only steps."""

import pytest

from pwm.config.mission_rules import Rule, authored_predecessors


def route():
    """Return a linear NPC route with two intermediate client steps."""
    return {
        11: (False, {"NextMisID0": 12}, (2, 3)),
        12: (True, {"NextMisID0": 13}, (2, 13)),
        13: (True, {"NextMisID0": 14}, (2, 3)),
        14: (False, {}, (2, 3)),
    }


def test_client_steps_require_explicit_local_route():
    """Bind the final contact only to a configured, server-backed predecessor."""
    rule = dict(limit_id=14, logic_id=30, action={"complete_on_accept": True})
    with pytest.raises(ValueError, match="Ambiguous predecessor"):
        authored_predecessors(route(), {14: Rule(**rule)}, {11})
    selected = {14: Rule(**rule, client_steps=[12, 13])}
    assert authored_predecessors(route(), selected, {11}) == {14: [11]}


@pytest.mark.parametrize(
    "steps, changes, existing",
    [
        ([13], {}, {11}),
        ([13, 12], {}, {11}),
        ([12, 13, 13], {}, {11}),
        ([12, 13], {}, set()),
        ([12, 13], {}, {11, 12}),
        ([12, 13], {12: (False, {"NextMisID0": 13}, (2, 3))}, {11}),
        ([12, 13], {12: (True, {"NextMisID0": 13, "NextMisID1": 15}, (2, 3))}, {11}),
        ([12, 13], {15: (False, {"NextMisID0": 13}, (2, 3))}, {11, 15}),
        ([12, 13], {15: (False, {"NextMisID0": 14}, (2, 3))}, {11, 15}),
        ([12, 13], {14: (False, {"NextMisID0": 12}, (2, 3))}, {11}),
    ],
)
def test_client_steps_never_skip_server_state_or_branches(steps, changes, existing):
    """Exercise all route checks independently of the schema validation."""
    rule = Rule(limit_id=14, logic_id=30, action={"complete_on_accept": True}, client_steps=[12, 13]).model_copy(
        update={"client_steps": steps}
    )
    with pytest.raises(ValueError, match="client steps"):
        authored_predecessors(route() | changes, {14: rule}, existing)
