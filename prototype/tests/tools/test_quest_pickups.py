"""Require explicit quantities for collection bridges in the bulk compiler."""

import pytest
from compile_quest_balance import Offer
from quest_batch_routes import Admissions, resolve_routes


def bridge(*, automatic=False, **settings):
    """Resolve a mounted client collection step between two server NPC missions.

    Args:
        automatic: Follow the automatic report route instead of the next giver.
        settings: Operator admissions for this run.

    Returns:
        Dependency record of the visible successor.
    """
    graph = {
        11: (False, {"NextMisID0": 12}, (2, 3)),
        12: (True, {"NextMisID0": 13}, (3 if automatic else 2, 9)),
        13: (False, {}, (3, 3) if automatic else (2, 6)),
    }
    rows = {13: {"AutoAccept": str(int(automatic)), "AutoComit": "0", "AutoAcceptTrigerType": "1"}}
    steps = {12: {"AutoComit": str(int(automatic)), "LogicID1": "0" if automatic else "15"}}
    return resolve_routes(graph, rows, Admissions.model_validate(settings), {11}, steps=steps)[13]


@pytest.mark.parametrize(("automatic", "counts"), [(False, [1, 1, 1]), (True, [3])])
def test_collection_counts_are_attached_to_the_client_link(automatic, counts):
    """Keep the original parent and acceptance mode through a required collection."""
    assert bridge(automatic=automatic).blocked == "pickup_counts"
    route = bridge(automatic=automatic, pickups={"12": counts})
    assert not route.blocked
    assert route.parents == (11,)
    assert route.fields["client_steps"] == [12]
    assert route.fields["pickup_counts"] == counts
    assert ("automatic_from" in route.fields) == automatic


@pytest.mark.parametrize("counts", [[], [0], [1, 1, 2, 1]])
def test_invalid_objective_counts(counts):
    """No empty target, nonpositive count or fourth logic slot."""
    with pytest.raises(ValueError):
        bridge(pickups={"12": counts})


def test_pickup_cannot_replace_a_server_step():
    """Never infer a client pickup from a local count alone."""
    with pytest.raises(ValueError, match="pickup"):
        bridge(pickups={"13": [1]})


def test_repeat_rejects_mutated_requirements():
    """Persist exactly the admitted quantities through later passes."""
    settings = Admissions(pickups={"12": [2]})
    current = Offer(client_steps=[12], pickup_counts=[2])
    assert not settings.remaining({"13": current}).pickups
    with pytest.raises(ValueError, match="pickup"):
        settings.remaining({"13": Offer(client_steps=[12])})
    with pytest.raises(ValueError, match="pickup"):
        settings.remaining({"13": Offer(client_steps=[12], pickup_counts=[1])})
    with pytest.raises(ValueError, match="pickup"):
        Offer(client_steps=[12, 14], pickup_counts=[1])
