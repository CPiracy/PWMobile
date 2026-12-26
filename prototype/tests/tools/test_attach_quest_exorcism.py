"""Verify the exorcism assignments and their mounted client transitions."""

from pathlib import Path

import pytest
from attach_quest_exorcism import attach_rows, read_pack

from pwm.config.quests import Quest
from pwm.game.global_missions import parse_missions

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-exorcism-dust.toml"
CONTACT = {"data_id": 6387, "position": [1.0, 2.0, 3.0], "radius": 0.8}


def previous_rows():
    """Represent the two routes that existed in the assembled 2480 profile."""
    rows = []
    for key, parent in ((2183, None), (2312, 2183), (2308, None), (2313, 2308)):
        rows.append(
            {
                "mission_id": key,
                "prerequisite_id": parent,
                "scene_class": 11,
                "npc": CONTACT,
                "turn_in_npc": CONTACT,
                "action": {"speak": True},
                "experience": 2,
                "silver": 3,
            }
        )
    return rows


def test_attach_inserts_real_server_steps_and_preserves_client_action_identity():
    """Add one server quest and replace both old bypasses without changing rewards."""
    pack = read_pack(PACK)
    rows = attach_rows(previous_rows(), pack, CONTACT, CONTACT, (1.0, 2.0, 3.0), [1, 5])
    for row in rows:
        Quest.model_validate({key: value for key, value in row.items() if value is not None})
    missions = parse_missions(rows)
    assert list(missions) == [2183, 2308, 2310, 2312, 2313]
    assert missions[2308].prerequisites == ()
    production = missions[2310]
    assert production.prerequisites == (2308,)
    assert production.excluded_missions == (2312,)
    assert production.copy_scene.scene_class == 84
    assert production.copy_scene.production.material == pack["recipe"]["material"]
    assert production.copy_scene.production.product == pack["recipe"]["product"]
    assert production.copy_scene.allowed_professions == (1, 5)
    assert production.pickup_prerequisite.pickup_mission_id == 2309
    assert [target.objects[0].object_id for target in production.pickup_prerequisite.targets] == [502, 503, 504]
    assert production.pickup_prerequisite.grant_item.quantity == 1
    assert missions[2312].prerequisites == (2310,)
    assert missions[2312].legacy_admission.prerequisite_id == 2183
    assert missions[2312].legacy_admission.turn_in_npc.scene_class == 11
    assert missions[2312].pickup_prerequisite.pickup_mission_id == 2311
    assert missions[2312].pickup_prerequisite.consume_item.item_id == production.copy_scene.production.product
    assert missions[2312].pickup_prerequisite.accept_on_completion
    assert missions[2312].experience == 2 and missions[2312].silver == 3
    assert missions[2313].prerequisites == (2312,)
    assert missions[2313].legacy_admission.prerequisite_id == 2308
    assert attach_rows(rows, pack, CONTACT, CONTACT, (1.0, 2.0, 3.0), [1, 5]) == rows


@pytest.mark.parametrize("mission_id", [2183, 2308, 2312, 2313])
def test_attach_refuses_unrelated_or_incomplete_predecessor_profiles(mission_id):
    """Refuse an input without the established chain or its old report to migrate."""
    pack = read_pack(PACK)
    incomplete = [row for row in previous_rows() if row["mission_id"] != mission_id]
    with pytest.raises(ValueError, match="base"):
        attach_rows(incomplete, pack, CONTACT, CONTACT, (1.0, 2.0, 3.0), [1])


def test_attach_preserves_the_earlier_branch_depending_on_the_relocated_report():
    """Relocate the legacy branch after its new parent while retaining its links."""
    pack = read_pack(PACK)
    rows = previous_rows()
    report = rows[1]
    rows[2:2] = [
        report | {"mission_id": 2319, "prerequisite_id": 2312},
        report | {"mission_id": 2320, "prerequisite_id": 2319},
    ]
    patched = attach_rows(rows, pack, CONTACT, CONTACT, (1.0, 2.0, 3.0), [1])
    missions = parse_missions(patched)
    assert missions[2319].prerequisites == (2312,)
    assert missions[2320].prerequisites == (2319,)
