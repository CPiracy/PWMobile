"""Reconcile quest rewards with banked level costs and explicit ascension gates."""

import pytest
from quest_profile_balance import first_level_shortfall, profile_balance, profile_gates
from quest_profile_funding import funded_history
from quest_progression_routes import level_requirement
from quest_xp_supply import verify_xp_supply, xp_profile_id
from test_quest_xp_supply import SOURCE, receipt, settings

from pwm.db.missions import ACCEPTED, TURNED_IN
from pwm.game.global_game import Scene
from pwm.game.global_missions import parse_missions

PRICE = {1: 0, 2: 4, 3: 10}
CROSSING = {2: 30}


def career(award):
    """Use a two-step milestone and a separate mandatory advancement report."""
    profile = settings()
    first = profile["quest"][0]
    profile["quest"] = [
        dict(first, experience=award, auto_accept_next=20),
        {
            "mission_id": 20,
            "scene_class": 6,
            "npc": None,
            "prerequisite_id": 1,
            "personal_level_report": True,
            "action": {"ready_for_ascension": 2},
        },
        dict(first, mission_id=30, experience=0, prerequisite_id=20),
        dict(first, mission_id=40, experience=90, prerequisite_id=30, access={"min_level": 3}),
        dict(first, mission_id=50, experience=1, prerequisite_id=None),
    ]
    profile["progression"]["automatic"]["ascension_gates"] = {"2": 30}
    return profile


@pytest.mark.parametrize("award", [9, 10, 12])
def test_prepaid_readiness_is_not_an_automatic_level_or_a_second_cost(award):
    """Keep surplus XP on the locked level and reject an unearned readiness report."""
    profile = career(award)
    scene = Scene(6, (0, 0, 0))
    paid = {str(key): TURNED_IN for key in (1, 20, 30)}
    saved = [2, award - 4]
    receipts = [receipt(1, (1, 0), saved, {"1": TURNED_IN, "20": ACCEPTED})]
    witness = {"profile_id": xp_profile_id(scene, profile), "model": "1:0", "receipts": receipts, "final": saved}
    result = verify_xp_supply(scene, profile, SOURCE, [witness])["models"]["1:0"]
    assert [result["level"], result["experience"]] == saved
    receipts.append(receipt(20, saved, saved, {"1": TURNED_IN, "20": TURNED_IN}))
    if award < 10:
        with pytest.raises(ValueError, match="20"):
            verify_xp_supply(scene, profile, SOURCE, [witness])
        return
    receipts.append(receipt(30, saved, saved, paid))
    result = verify_xp_supply(scene, profile, SOURCE, [witness])["models"]["1:0"]
    assert [result["level"], result["experience"]] == saved
    receipts[0]["after"] = [3, award - 10]
    with pytest.raises(ValueError, match="receipt"):
        verify_xp_supply(scene, profile, SOURCE, [witness])


@pytest.mark.parametrize(("award", "ready"), [(8, False), (9, True), (10, True)])
def test_budget_uses_prior_receipts_and_keeps_higher_levels_conditional(award, ready):
    """Credit only payments that can precede a level gate on the same route."""
    profile = career(award)
    missions = parse_missions(profile["quest"])
    capacity = profile_balance(missions, profile, include_order=True)
    state = capacity["models"]["1:0"]
    assert (state["unconditional_level"], state["maximum"]) == (2, 3)
    assert state["ascension_gates"] == CROSSING
    assert level_requirement(3, capacity)["reason"] == "manual_gate_unverified"
    paid = state["quest_xp_bound"]
    assert paid["level"] == 2 and paid["experience"] == award + 1
    assert (20 in paid["missions"]) == (30 in paid["missions"]) == ready
    assert 40 not in paid["missions"]
    if award == 9:
        assert paid["ordered_turn_ins"].index(50) < paid["ordered_turn_ins"].index(20)
    gates, *_ = profile_gates(missions)
    assert gates[20].min_level == 2
    route = [missions[key] for key in (1, 20, 30)]
    fault = first_level_shortfall(route, gates, PRICE, ascension_gates=CROSSING)
    if award < 10:
        assert (fault["mission_id"], fault["required_xp"], fault["preceding_xp"]) == (20, 10, award)
    else:
        assert fault is None
    proposal = funded_history(missions, gates, (1, 20, 30), (1, 50), 1, PRICE, level_ceiling=2)
    assert proposal == {8: None, 9: (1, 50, 20, 30), 10: (1, 20, 30)}[award]


def test_gate_receipt_and_money_alone_cannot_replace_the_manual_advance():
    """Flag the next explicit command even with enough XP and the prerequisite paid."""
    missions = parse_missions(career(13)["quest"])
    gates, *_ = profile_gates(missions)
    route = [missions[key] for key in (1, 20, 30, 40)]
    fault = first_level_shortfall(route, gates, PRICE, ascension_gates=CROSSING)
    assert fault["mission_id"] == 40
    assert fault["reason"] == "manual_ascension_required"
    assert (fault["boundary"], fault["gate_mission"], fault["gate_paid"]) == (2, 30, True)
    assert first_level_shortfall(route[-1:], gates, PRICE, starting_level=3, ascension_gates=CROSSING) is None
