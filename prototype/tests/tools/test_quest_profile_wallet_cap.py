"""Check mission payout limits with the native signed silver wallet cap."""

import json

import pytest
from quest_profile_balance import path_resources, read_saved_states

from pwm.config.quests import ItemOperationTarget
from pwm.db.missions import COMPLETED
from pwm.game.global_missions import MissionProfile
from pwm.game.global_shop import MAX_BALANCE


@pytest.mark.parametrize("opening,overflow", [(MAX_BALANCE - 9, False), (MAX_BALANCE - 8, True)])
def test_payout_at_wallet_capacity(opening, overflow):
    """Match the native guard on the nine-silver 142 reward."""
    quest = MissionProfile(11, 142, None, None, None, 6, None, silver=9)
    snapshot = {"stages": {142: COMPLETED}, "silver": opening, "items": {}}
    expected = {"mission_id": 142, "kind": "silver_capacity", "need": 9, "available": 8} if overflow else None
    assert path_resources([quest], 0, None, snapshot=snapshot)["first_unfunded_operation"] == expected


def test_forge_debit_opens_room_in_the_same_wallet_before_its_reward():
    """Let 647 pay its reward only after the actual recipe can consume supplies."""
    operation = ItemOperationTarget.model_validate(
        {
            "kind": "craft",
            "item_id": 35350,
            "count": 1,
            "source_id": 1,
            "count_by": "operations",
            "forge_recipe": {
                "silver": 10000,
                "materials": [
                    {"item_id": 8802, "quantity": 1},
                    {"item_id": 8600, "quantity": 1},
                    {"item_id": 8500, "quantity": 10},
                ],
            },
        }
    )
    forge = MissionProfile(6, 647, None, None, None, 0, None, silver=100, item_operation=operation)
    snapshot = {"stages": {}, "silver": MAX_BALANCE, "items": {8802: 1, 8600: 1, 8500: 10}}
    report = path_resources([forge], 0, None, snapshot=snapshot)
    assert report["first_unfunded_operation"] is None
    assert report["fees"] == 10_000 and report["silver"] == -9900
    paid = path_resources([forge], 0, None, snapshot={"stages": {647: COMPLETED}, "silver": MAX_BALANCE - 99})
    assert paid["fees"] == 0
    assert paid["first_unfunded_operation"] == {
        "mission_id": 647,
        "kind": "silver_capacity",
        "need": 100,
        "available": 99,
    }


@pytest.mark.parametrize("balance", [-1, MAX_BALANCE + 1])
def test_reject_out_of_range_saved_wallet(tmp_path, balance):
    """Reject a saved amount that cannot be represented by the native wallet."""
    path = tmp_path / "saved.json"
    path.write_text(json.dumps({"0:0": {"stages": {}, "silver": balance}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid saved role 0:0"):
        read_saved_states(path)


def test_save_at_maximum_is_valid_and_zero_reward_can_settle(tmp_path):
    """Accept an exact native limit without inferring an overflow on zero."""
    path = tmp_path / "saved.json"
    path.write_text(json.dumps({"0:0": {"stages": {}, "silver": MAX_BALANCE}}), encoding="utf-8")
    saved = read_saved_states(path)["0:0"]
    assert saved["silver"] == MAX_BALANCE
    quest = MissionProfile(1307, 4460, None, None, None, 0, None)
    assert path_resources([quest], 0, None, snapshot=saved)["first_unfunded_operation"] is None
