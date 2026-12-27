"""Keep a shared civic contact unique when composing commerce and growth."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from attach_quest_trade import TradeRoute, merchant_additions

from pwm.game.global_game import SceneNpc

ELDER = SceneNpc(50509002, 9014, (165.25, 300.01, 190.25), 1, 1)
ROUTE = TradeRoute(
    scene_class=6,
    first_server_id=50509000,
    radius=2,
    merchants=[list(ELDER.position) if i == 2 else [150 + i, 300, 180] for i in range(10)],
)
MODELS = [3400, 11200, ELDER.data_id, 5695, 11084, 5418, 5671, 22509, 5427, 5426]


def additions(local, other=()):
    """Request assembly on a dry test map with a variable existing cast.

    Args:
        local: Actors already on the trade map.
        other: Actors occupying another map.

    Returns:
        Actors missing from the trade map.
    """
    scene = SimpleNamespace(
        class_id=6,
        npcs=local,
        ground_profile=None,
        accepts_entry_position=lambda point, profile: True,
        ground=SimpleNamespace(in_water=lambda point: False),
    )
    return merchant_additions(ROUTE, {6: scene, 11: SimpleNamespace(class_id=11, npcs=other)}, MODELS)


def test_same_elder_supplies_two_features_without_a_second_actor():
    """Preserve the exact instance installed by the growth catalog."""
    all_ten = additions(())
    assert len(all_ten) == 10
    assert additions((ELDER,)) == all_ten[:2] + all_ten[3:]
    assert additions((), (replace(ELDER, server_id=13),)) == all_ten


@pytest.mark.parametrize(
    "change",
    [
        {"server_id": 81},
        {"data_id": 82},
        {"position": (165.25, 299, 190.25)},
        {"force": 3},
        {"level": 9},
        {"recovery_silver": 1},
    ],
)
def test_contact_mismatch_is_not_silently_merged(change):
    """Refuse aliased actors and mismatched placement or service rules.

    Args:
        change: A single incompatible feature of the installed elder.
    """
    with pytest.raises(ValueError, match="9014"):
        additions((replace(ELDER, **change),))


def test_duplicate_occupancy_is_ambiguous():
    """Reject duplicate instance IDs even across different scenes."""
    for local, other in [((ELDER, ELDER), ()), ((ELDER,), (ELDER,)), ((), (ELDER,))]:
        with pytest.raises(ValueError, match="9014"):
            additions(local, other)
