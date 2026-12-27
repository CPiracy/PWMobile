"""Check exact acceptance, item activity and settlement costs on a single path."""

from unittest.mock import patch

import pytest
from quest_profile_balance import daily_availability, path_resources, target_histories

from pwm.config.mission_trade_cycle import TradePrerequisite
from pwm.config.quests import ItemOperationTarget
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_missions import MissionProfile, parse_mission


@pytest.fixture
def book_delivery():
    """Represent pages issued at acceptance and combined into a delivered note."""
    operation = ItemOperationTarget.model_validate(
        {
            "kind": "deliver",
            "item_id": 1164,
            "count": 1,
            "source_id": 5727,
            "use_recipe": {
                "trigger_item": 1160,
                "materials": [{"item_id": key, "quantity": 1} for key in range(1160, 1164)],
            },
        }
    )
    return MissionProfile(
        11,
        4181,
        None,
        None,
        None,
        10,
        None,
        item_operation=operation,
        entry_items=tuple((key, 1) for key in range(1160, 1164)),
        items=((1165, 1),),
    )


def test_delivery_prices_its_recipe_after_entry_and_before_turn_in(book_delivery):
    """Cover the product from the recipe without demanding a fifth starting item."""
    report = path_resources([book_delivery], 1, None, snapshot={"items": {}, "silver": 0}, include_ledger=True)
    assert report["required_items"] == {}
    assert report["items"] == {1165: 1}
    assert report["first_unfunded_operation"] is None
    (step,) = report["ledger"]
    assert step["entry_grants"] == dict(book_delivery.entry_items)
    assert step["event_costs"] == dict(book_delivery.entry_items)
    assert step["event_grants"] == {1164: 1}
    assert step["costs"] == {1164: 1}
    assert step["grants"] == {1165: 1}
    assert step["experience_before"] == 0 and step["experience"] == 10


def test_saved_recipe_does_not_repeat_consumption_but_requires_the_product(book_delivery):
    """Resume a valid native assembly receipt and still check the saved inventory."""
    snapshot = {"items": {1164: 1}, "stages": {4181: ACCEPTED}, "item_operation_receipts": [4181]}
    report = path_resources([book_delivery], 1, None, snapshot=snapshot, include_ledger=True)
    assert report["first_unfunded_operation"] is None
    assert report["required_items"] == {1164: 1}
    assert "entry_grants" not in report["ledger"][0] and "event_costs" not in report["ledger"][0]
    missing = path_resources([book_delivery], 1, None, snapshot=snapshot | {"items": {}})
    assert missing["first_unfunded_operation"]["item_id"] == 1164


@pytest.mark.parametrize(
    "stage,paid_day,attempts,expected",
    [
        (None, None, [], "start"),
        (None, None, [5261], "used"),
        (ACCEPTED, None, [5261], "resume"),
        (COMPLETED, None, [], "resume"),
        (TURNED_IN, 100, [5261], "used"),
        (TURNED_IN, 99, [], "reopen"),
        (TURNED_IN, None, [], "undated_payout"),
    ],
)
def test_daily_offer_distinguishes_paid_same_day_and_saved_attempt(stage, paid_day, attempts, expected):
    """Match the native daily quota while allowing an active attempt to resume."""
    snapshot = {
        "world_day": 100,
        "daily_attempts": attempts,
        "daily_payout_days": {5261: paid_day} if paid_day is not None else {},
    }
    assert daily_availability(5261, stage, snapshot)["kind"] == expected


def test_paid_recurring_trade_receipt_can_unlock_the_ordinary_mission():
    """Only the recorded family satisfies its ordinary follow-up, without pricing it twice."""
    trade = TradePrerequisite(family_id=21, mission_id=2049)
    target = MissionProfile(11, 3004, None, None, None, 2, None, trade_prerequisite=trade)
    models = {"1:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}

    def history(family):
        """Project the same role after one recorded trade payment."""
        saved = {"1:0": {"stages": {}, "paid_trade_steps": [[family, 2049]]}}
        return target_histories({3004: target}, models, [3004], saved_states=saved)["models"]["1:0"][3004]

    assert history(20)["unresolved_parents"] == [2049]
    paid = history(21)
    assert paid["turn_ins"] == [3004]
    assert paid["resource_estimate"]["experience"] == 2


def test_return_to_a_repeatable_daily_after_the_paid_world_day():
    """Leave a saved first payout in place until the next eligible attempt."""
    repeat = MissionProfile(11, 5261, None, None, None, 1, None, repeat_daily=True)
    models = {"1:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    saved = {"stages": {5261: TURNED_IN}, "world_day": 100, "daily_payout_days": {5261: 100}}
    today = target_histories({5261: repeat}, models, [5261], saved_states={"1:0": saved})["models"]["1:0"][5261]
    tomorrow = target_histories(
        {5261: repeat},
        models,
        [5261],
        saved_states={"1:0": saved | {"world_day": 101}},
    )["models"]["1:0"][5261]
    assert today["reason"] == "daily_used"
    assert tomorrow["turn_ins"] == [5261] and tomorrow["daily"]["kind"] == "reopen"


def test_identical_creation_models_share_one_route_replay():
    """Reuse the default result without applying it to a saved role."""
    quest = MissionProfile(11, 100, None, None, None, 2, None)
    state = {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}
    models = {"1:0": state, "1:1": state}
    with patch("quest_profile_balance.path_resources", wraps=path_resources) as quote:
        rows = target_histories({100: quest}, models, [100])["models"]
        assert rows["1:0"] == rows["1:1"]
        quote.assert_called_once()
        quote.reset_mock()
        target_histories({100: quest}, models, [100], saved_states={"1:0": {"stages": {}}})
        assert quote.call_count == 2


def test_paid_exchange_issues_the_token_at_acceptance_and_consumes_it_once():
    """Match the native barter even when the character starts without its token."""
    operation = ItemOperationTarget(
        kind="exchange",
        item_id=402,
        count=2,
        source_id=1,
        payment={"item_id": 401, "quantity": 1},
        entry_fee_silver=17,
    )
    quest = MissionProfile(11, 7001, None, None, None, 0, None, item_operation=operation)
    fresh = path_resources([quest], 1, None, snapshot={"items": {}, "silver": 17}, include_ledger=True)
    assert fresh["first_unfunded_operation"] is None
    assert fresh["required_items"] == {} and fresh["items"] == {402: 2}
    assert fresh["ledger"][0]["entry_grants"] == {401: 1}
    assert fresh["ledger"][0]["silver_debits"] == {"acceptance": 17}
    saved = {"stages": {7001: ACCEPTED}, "items": {401: 1}, "silver": 0}
    resumed = path_resources([quest], 1, None, snapshot=saved, include_ledger=True)
    assert resumed["first_unfunded_operation"] is None
    assert resumed["fees"] == 0 and "entry_grants" not in resumed["ledger"][0]


def test_an_acceptance_material_precedes_a_later_forge_debit():
    """Report the first failing transaction before trying to fund a later operation."""
    operation = ItemOperationTarget.model_validate(
        {
            "kind": "craft",
            "item_id": 6206,
            "source_id": 5727,
            "count": 1,
            "count_by": "operations",
            "forge_recipe": {
                "materials": [{"item_id": 8802, "quantity": 1}, {"item_id": 8600, "quantity": 1}],
                "silver": 10000,
            },
        }
    )
    quest = MissionProfile(
        11,
        640,
        None,
        None,
        None,
        0,
        None,
        item_operation=operation,
        entry_cost=((12, 1),),
        entry_items=((8802, 1), (8600, 1)),
    )
    report = path_resources([quest], 1, None, snapshot={"items": {}, "silver": 0}, include_ledger=True)
    assert report["first_unfunded_operation"] == {
        "mission_id": 640,
        "kind": "item",
        "item_id": 12,
        "need": 1,
        "available": 0,
    }
    assert report["ledger"][0]["silver_debits"] == {"activity": 10000}


@pytest.fixture
def dust_trial():
    """Represent the timed gathering prerequisite and the personal room's Dust recipe."""
    targets = [
        {"count": 1, "objects": [{"position": point, "radius": 2.0, "object_id": object_id, "seconds": 2}]}
        for object_id, point in (
            (502, [144.17, 306.51, 155.15]),
            (503, [164.79, 307.52, 189.98]),
            (504, [182.26, 314.09, 231.01]),
        )
    ]
    return parse_mission(
        {
            "scene_class": 34,
            "mission_id": 2310,
            "prerequisite_id": 2308,
            "npc": {"position": [180.57, 308.14, 139.78], "radius": 2.0, "data_id": 2723},
            "action": {
                "copy_scene": {
                    "min_level": 1,
                    "professions": [0],
                    "scene_class": 84,
                    "excluded_missions": [],
                    "return_position": [180.57, 308.14, 139.78],
                    "enter_on_accept": False,
                    "events": [
                        {
                            "interaction": {"position": [124.93, 305.0, 92.94], "radius": 2.0},
                            "recipe": {"material": 1030, "quantity": 1, "product": 6997},
                        }
                    ],
                }
            },
            "pickup_prerequisite": {
                "pickup_mission_id": 2309,
                "scene_class": 34,
                "confirm_after_contact": True,
                "targets": targets,
                "grant_item": {"item_id": 1030, "quantity": 1},
            },
        },
        None,
    )


def test_confirmed_gathering_supplies_its_following_copy_recipe(dust_trial):
    """Price the complete 2309 receipt before 2310 uses its sole granted kit."""
    fresh = path_resources([dust_trial], 0, None, snapshot={"items": {}, "silver": 0}, include_ledger=True)
    assert fresh["first_unfunded_operation"] is None
    assert fresh["required_items"] == {} and fresh["items"] == {6997: 1}
    (receipt,) = fresh["ledger"][0]["pickup_before_acceptance"]
    assert receipt == {"mission_id": 2309, "costs": {}, "grants": {1030: 1}}


@pytest.mark.parametrize("saved", [{"stages": {2310: ACCEPTED}}, {"pickup_receipts": [2309]}])
def test_an_existing_pickup_receipt_does_not_replace_a_missing_kit(dust_trial, saved):
    """Keep the saved inventory after an earlier issuance of the quest kit."""
    report = path_resources([dust_trial], 0, None, snapshot={"items": {}, "silver": 0, **saved})
    assert report["first_unfunded_operation"]["item_id"] == 1030
