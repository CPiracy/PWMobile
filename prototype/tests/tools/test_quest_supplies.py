"""Verify native purchases and item hand-ins when attaching the G3 supply pack."""

import sys
from pathlib import Path

import pytest

from pwm.config.base import read_profile_document
from pwm.game.global_missions import parse_missions

EXPERIMENTS = Path(__file__).resolve().parents[3] / "experiments"
sys.path.insert(0, str(EXPERIMENTS))

from attach_quest_supplies import DEFAULT_PACK, attach_rows  # noqa: E402


@pytest.mark.parametrize(
    ("key", "actor", "scene", "parent"),
    [
        (2048, 9006, 34, None),
        (2841, 6449, 91, 2840),
        (4181, 5727, 6, 4180),
        (3243, 6406, 6, 3242),
        (3304, 9032, 4, 3303),
    ],
)
def test_supply_objective_matches_contact_progress_and_cost(key, actor, scene, parent):
    """Check that the real purchase and hand-in rules preserve their native conditions.

    Args:
        key: Quest requiring the verified item operation.
        actor: Native NPC template number.
        scene: Public map of the NPC.
        parent: Required prior paying quest, when available.
    """
    pack = read_profile_document(DEFAULT_PACK)
    npc = {"data_id": actor, "position": [1.0, 3.0, 5.0], "radius": 2.0}
    base = [
        {
            "mission_id": parent_id,
            "prerequisite_id": None,
            "scene_class": 91,
            "npc": {"data_id": 6449, "position": [1.0, 3.0, 5.0], "radius": 2.0},
            "action": {"speak": True},
        }
        for parent_id in (2840, 4180, 3242, 3303)
    ]
    quests = parse_missions(
        attach_rows(
            base,
            pack,
            {
                2048: dict(npc, data_id=9006),
                2841: dict(npc, data_id=6449),
                4181: dict(npc, data_id=5727),
                3243: dict(npc, data_id=6406),
                3304: dict(npc, data_id=9032),
            },
            {3243: (10, 2, 10), 3304: (11, 3, 11)},
            [1, 2],
        )
    )
    quest = quests[key]
    assert quest.npc.data_id == quest.turn_in_npc.data_id == actor
    assert quest.scene_class == quest.turn_in_npc.scene_class == scene
    assert quest.prerequisite_id == parent
    if key == 2048:
        assert quest.access.min_level == 39
        assert quest.pay_silver == 1000
        assert quest.items == ((1042, 1),)
    elif key == 2841:
        op = quest.item_operation
        assert (op.kind, op.item_id, op.count, op.source_id, op.issue_at_accept) == ("deliver", 6302, 4, actor, False)

    elif key == 4181:
        assert quest.access.min_level == 200 and quest.item_operation.item_id == 1164
        assert tuple(entry.item_id for entry in quest.item_operation.use_recipe.materials) == tuple(range(1160, 1164))
        assert quest.entry_items == tuple((key, 1) for key in range(1160, 1164))
        assert quest.items == ((1165, 1),)
    else:
        copy = quest.copy_scene
        assert copy.scene_class == (328 if key == 3243 else 359)
        assert not copy.enter_on_accept and copy.allowed_professions == (1, 2)
        assert quest.entry_items == tuple(copy.production.ingredients)
        assert copy.production.product == (6206 if key == 3243 else 1051)
