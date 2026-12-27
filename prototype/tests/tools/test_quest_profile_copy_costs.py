"""Check costs after personal story progress already saved by the server."""

import json
from dataclasses import replace

import pytest
from quest_profile_balance import path_resources, read_saved_states

from pwm.config.quests import ItemAmount
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_missions import parse_mission


@pytest.fixture
def jade_search():
    """Represent the two native interactions of 4460 and its issued Red Jade."""
    return parse_mission(
        {
            "mission_id": 4460,
            "scene_class": 1307,
            "entry_items": [{"item_id": 8603, "quantity": 1}],
            "npc": {"position": [52.93, 316.11, 97.56], "radius": 2, "data_id": 8792},
            "action": {
                "copy_scene": {
                    "min_level": 369,
                    "professions": list(range(15)),
                    "scene_class": 545,
                    "excluded_missions": [],
                    "return_position": [52.93, 316.11, 97.56],
                    "enter_on_accept": False,
                    "events": [
                        {
                            "interaction": {"position": [58.64, 315.02, 97.26], "radius": 0.65},
                            "consume_item": {"item_id": 8603, "quantity": 1},
                        },
                        {"interaction": {"position": [64.64, 314.35, 95.26], "radius": 0.65}},
                    ],
                },
            },
            "turn_in_npc": {"position": [52.93, 316.11, 97.56], "radius": 2, "data_id": 8792},
        },
        None,
    )


@pytest.mark.parametrize(
    "stages,phases,opening,entry,event,shortfall",
    [
        ({}, {}, {}, {8603: 1}, {8603: 1}, None),
        ({4460: ACCEPTED}, None, {}, {}, {8603: 1}, 8603),
        ({4460: ACCEPTED}, {4460: 0}, {8603: 1}, {}, {8603: 1}, None),
        ({4460: ACCEPTED}, {4460: 1}, {}, {}, {}, None),
        ({4460: COMPLETED}, {}, {}, {}, {}, None),
    ],
)
def test_jade_is_issued_and_consumed_only_once(jade_search, stages, phases, opening, entry, event, shortfall):
    """Price the same room from fresh acceptance, each active phase and completion."""
    snapshot = {"items": opening, "stages": stages}
    if phases is not None:
        snapshot["copy_event_phases"] = phases
    report = path_resources([jade_search], 0, None, snapshot=snapshot, include_ledger=True)
    (step,) = report["ledger"]
    assert step.get("entry_grants", {}) == entry
    assert step.get("event_costs", {}) == event
    deficit = report["first_unfunded_operation"]
    assert (deficit["item_id"] if deficit else None) == shortfall
    assert report["items"] == ({8603: -1} if event and not entry else {})


def test_partial_story_still_prices_pending_material(jade_search):
    """Keep a later cost when the earlier phase is already recorded."""
    copy = jade_search.copy_scene
    second = replace(copy.events[1], consume_item=ItemAmount(item_id=4015, quantity=2))
    quest = replace(jade_search, copy_scene=replace(copy, events=(copy.events[0], second)))
    snapshot = {"items": {}, "stages": {4460: ACCEPTED}, "copy_event_phases": {4460: 1}}
    report = path_resources([quest], 0, None, snapshot=snapshot)
    assert report["required_items"] == {4015: 2}
    assert report["first_unfunded_operation"] == {
        "mission_id": 4460,
        "kind": "item",
        "item_id": 4015,
        "need": 2,
        "available": 0,
    }


@pytest.mark.parametrize("phase", [2, 20])
def test_phase_cannot_skip_past_story(jade_search, phase):
    """Reject phase markers the mounted quest cannot save while active."""
    snapshot = {"stages": {4460: ACCEPTED}, "copy_event_phases": {4460: phase}}
    with pytest.raises(ValueError, match="Invalid saved copy phase for mission 4460"):
        path_resources([jade_search], 0, None, snapshot=snapshot)


def test_price_paid_story_phase_while_waiting_for_a_battle(jade_search):
    """Allow a terminal event index while the native copy still has a fight to clear."""
    copy = replace(jade_search.copy_scene, defeat_targets=(987,))
    quest = replace(jade_search, copy_scene=copy)
    snapshot = {"items": {}, "stages": {4460: ACCEPTED}, "copy_event_phases": {4460: 2}}
    report = path_resources([quest], 0, None, snapshot=snapshot)
    assert report["first_unfunded_operation"] is None
    assert report["required_items"] == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"copy_event_phases": []},
        {"copy_event_phases": {"0": 1}},
        {"copy_event_phases": {"jade": 1}},
        {"copy_event_phases": {"04460": 1, "4460": 0}},
        {"copy_event_phases": {"4460": True}},
        {"copy_event_phases": {"4460": -1}},
        {"copy_event_phases": {"4460": 0.5}},
        {"copy_event_phases": {"4460": 1}, "stages": {}},
        {"copy_event_phases": {"4460": 1}, "stages": {"4460": COMPLETED}},
        {"copy_event_phases": {"4460": 1}, "stages": {"4460": TURNED_IN}},
    ],
)
def test_invalid_saved_copy_receipt_is_rejected(tmp_path, fields):
    """Reject malformed receipts and receipts outside an active acceptance."""
    state = tmp_path / "saved.json"
    state.write_text(json.dumps({"0:0": {"stages": {"4460": ACCEPTED}, **fields}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid saved copy_event_phases"):
        read_saved_states(state)


def test_saved_copy_receipt_uses_numeric_mission_id(tmp_path):
    """Convert the JSON mission key for both a first and a resumed phase."""
    state = tmp_path / "saved.json"
    source = {"stages": {"4460": ACCEPTED, "4727": ACCEPTED}, "copy_event_phases": {"4460": 1, "4727": 0}}
    state.write_text(json.dumps({"0:0": source}), encoding="utf-8")
    assert read_saved_states(state)["0:0"]["copy_event_phases"] == {4460: 1, 4727: 0}
