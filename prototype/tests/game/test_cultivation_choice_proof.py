"""Verify that faction ranks require a real trial, the recorded answer and a report."""

from types import SimpleNamespace

import pytest

from pwm.db import missions as mission_store
from pwm.game.global_cultivation import CultivationRanks


@pytest.mark.parametrize(
    "answer, delivery, trial, expected",
    [
        (111, mission_store.ACCEPTED, mission_store.TURNED_IN, 61),
        (111, mission_store.COMPLETED, mission_store.TURNED_IN, 61),
        (111, mission_store.TURNED_IN, mission_store.COMPLETED, 61),
        (112, mission_store.TURNED_IN, mission_store.TURNED_IN, 61),
        (111, mission_store.TURNED_IN, mission_store.TURNED_IN, 71),
    ],
)
def test_choice_cultivation_requires_the_settled_path(monkeypatch, answer, delivery, trial, expected):
    """Keep the previous rank until the player's chosen promotion report is settled."""
    room = SimpleNamespace(defeat_targets=(45,))
    copy = SimpleNamespace(reach_cultivation=None, copy_scene=room)
    menu = SimpleNamespace(reach_cultivation=None, choice=(111, 112), prerequisites=(101,))
    report = SimpleNamespace(reach_cultivation=None, choice_prerequisite=110, choice_alternative=False, speak=True)
    ranks = CultivationRanks(
        [
            {"rank_id": 6, "level": 61, "camp": -1, "trial_missions": [100]},
            {
                "rank_id": 7,
                "level": 71,
                "camp": 0,
                "previous_rank": 6,
                "trial_missions": [111],
                "choice_proof": {"menu_id": 110, "trial_mission": 101},
            },
        ],
        {100: copy, 101: copy, 110: menu, 111: report},
    )
    monkeypatch.setattr(mission_store, "access_stages", lambda *_: {100: mission_store.TURNED_IN, 111: delivery})
    monkeypatch.setattr(mission_store, "mission_stage", lambda *_: trial)
    monkeypatch.setattr(mission_store, "selected_successor", lambda *_: answer)
    assert ranks.earned(None, 1).level == expected
