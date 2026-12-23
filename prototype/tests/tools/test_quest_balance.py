"""Exercise economy assignments independently from the gameplay catalog."""

import tomllib
from pathlib import Path

import pytest
from compile_quest_balance import BalancePlan, compile_balance


@pytest.fixture
def report():
    """Describe two linked jobs and a separate challenge with a shared reward."""
    return {
        "selected": 3,
        "missions": [
            {
                "mission_id": key,
                "references": {"limit_id": key + 1, "logic_id": key + 2, "bonus_id": None if key == 21 else 900},
            }
            for key in (20, 21, 22)
        ],
        "reference_summary": {
            "ambiguous_limit_ids": [],
            "reused_bonus_ids": [{"bonus_id": 900, "catalog_matches": 2, "selected_mission_ids": [20, 22]}],
        },
    }


@pytest.fixture
def plan():
    """Offer two manual jobs while reserving a future goal without activating it."""
    return {
        "payouts": {"basic": {"experience": 1, "silver": 2}, "short": {"experience": 2, "silver": 3}},
        "goals": [
            {"kind": "speak", "pay": "basic", "ids": [20]},
            {"kind": "wait", "pay": "short", "ids": [21], "seconds": 6},
            {"kind": "fish", "pay": "basic", "ids": [22], "counts": [2]},
        ],
        "offers": {"20": {"open_at_npc": True}, "21": {"event_id": 42}},
    }


def test_install_access_only_for_activated_offers(report, plan):
    """Keep conditions independent of the action, price and active subset."""
    plan["access"] = {"20": {"min_level": 3, "professions": [0, 2]}, "22": {"all_of": [21]}}
    result = compile_balance(report, plan)
    rules = {row["mission_id"]: row for row in result["rules"]}
    assert set(rules) == {20, 21}
    assert rules[20]["access"] == plan["access"]["20"] and "access" not in rules[21]
    assert result["fixed_rewards"]["900"] == plan["payouts"]["basic"]


@pytest.mark.parametrize(
    "access",
    [
        {"22": {"any_of": [22]}},
        {"23": {"all_of": [20]}},
        {"22": {"excluded": [21, 21]}},
        {"20": {"minimum_level": 1}},
        {"21": {"min_level": False}},
        {"20": {}},
    ],
)
def test_reject_invalid_access_even_before_activation(report, plan, access):
    """Validate unknown selectors, fields and unoffered conditions in the same pass."""
    with pytest.raises(ValueError):
        compile_balance(report, plan | {"access": access})


@pytest.mark.parametrize(("price", "target"), [("basic", "900"), ("short", None)])
def test_equipment_follows_the_profession_in_both_reward_paths(report, plan, price, target):
    """Preserve the fixed materials and profession choice in the emitted reward.

    Args:
        report: Numeric links including a mission without a bonus table row.
        plan: Local rewards and released offers.
        price: Payout group used for the material and weapon.
        target: Mounted bonus reference or None for a local reward.
    """
    reward = plan["payouts"][price]
    reward.update(items=[{"item_id": 25, "quantity": 1}], profession_items={"0": 87, "7": 99})
    draft = compile_balance(report, plan)
    actual = draft["fixed_rewards"][target] if target else draft["rules"][1]["fallback_reward"]
    assert actual == reward
    reward["profession_items"] = {"-1": 123}
    with pytest.raises(ValueError):
        compile_balance(report, plan)


def test_balance_exports_only_reviewed_offers(report, plan):
    """Keep disabled objectives out of the acceptance overlay.

    Args:
        report: Synthetic references with an absent and a shared bonus.
        plan: Local objective assignments and payouts.
    """
    draft = compile_balance(report, plan)
    assert draft["assigned_mission_ids"] == [20, 21]
    assert draft["unassigned_count"] == 1
    assert draft["fixed_rewards"] == {"900": {"experience": 1, "silver": 2}}
    first, second = draft["rules"]
    assert first["open_at_npc"] and first["action"] == {"complete_on_accept": True}
    assert second["action"] == {"countdown_seconds": 6}
    assert second["event_id"] == 42 and second["fallback_reward"] == plan["payouts"]["short"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda p: p["goals"].pop(), "coverage"),
        (lambda p: p["goals"][0]["ids"].append(22), "Duplicate"),
        (lambda p: p["goals"][2].update(pay="short"), "Conflicting"),
        (lambda p: p["goals"][2].update(pay="missing"), "Unknown"),
        (lambda p: p["offers"].update({"22": {}}), "Unsupported"),
        (lambda p: p["offers"].update({"24": {}}), "Unknown"),
        (lambda p: p["goals"][1].pop("seconds"), "Unsupported"),
        (lambda p: p["goals"][0].update(counts=[2]), "Unsupported"),
        (lambda p: p["payouts"]["basic"].update(silver=-1), "silver"),
    ],
)
def test_inconsistent_balance_is_rejected(report, plan, change, error):
    """Reject silent omissions, invalid prices and premature activation.

    Args:
        report: Synthetic references.
        plan: Valid proposal to mutate.
        change: One incompatible change.
        error: Expected failure text.
    """
    change(plan)
    with pytest.raises(ValueError, match=error):
        compile_balance(report, plan)


def test_acceptance_plan_has_unique_priced_goals():
    """Check that the reviewed plan remains a complete, nonoverlapping partition."""
    path = Path(__file__).parents[2] / "config" / "acceptance" / "quest-balance.toml"
    plan = BalancePlan.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    assigned = [key for goal in plan.goals for key in goal.ids]
    assert len(assigned) == len(set(assigned)) == 2694
    assert set(plan.completion) == {goal.kind for goal in plan.goals}
    assert {goal.pay for goal in plan.goals} == plan.payouts.keys()
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    for key in (2212, 2270, 2272, 2274, 5635):
        assert goals[key].kind == "cultivation_rank" and goals[key].radius is None
    for goal in plan.goals:
        payout = plan.payouts[goal.pay]
        if goal.kind in {"reach_level", "cultivation_rank", "next_daily_reset"}:
            assert payout.experience == 0
        if goal.kind == "pay_silver":
            assert payout.silver == 0 and goal.counts
        if goal.kind == "reach_level":
            assert goal.level is None and goal.stage is None
        if goal.kind == "defeat_all_groups":
            assert len(goal.counts) > 1

    report = {
        "selected": len(assigned),
        "missions": [
            {"mission_id": key, "references": {"limit_id": key + 1, "logic_id": key + 2, "bonus_id": key}}
            for key in assigned
        ],
        "reference_summary": {"ambiguous_limit_ids": [], "reused_bonus_ids": []},
    }
    draft = compile_balance(report, plan.model_dump(exclude_unset=True))
    assert sum(len(g.ids) for g in plan.goals if g.kind == "reach_level") == 140
    assert draft["fixed_rewards"].keys() == plan.offers.keys()
    assert len(draft["reserved_rewards"]) + len(plan.offers) == len(goals)
    for identifier, reward in draft["fixed_rewards"].items():
        assert reward == plan.payouts[goals[int(identifier)].pay].model_dump(exclude_none=True)


def test_reviewed_routes_price_distance_before_contact_type():
    """Compare measured short steps, long round trips, timed fishing and equivalent rides."""
    path = Path(__file__).parents[2] / "config" / "acceptance" / "quest-balance.toml"
    plan = BalancePlan.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    rewards = {key: plan.payouts[goal.pay] for goal in plan.goals for key in goal.ids}
    assert rewards[902] == rewards[912] == rewards[918]
    assert rewards[391] == rewards[392]
    assert rewards[2449] == rewards[2890]
    for metric in ("experience", "silver"):
        short, medium, long, timed = (getattr(rewards[key], metric) for key in (392, 5609, 2449, 5607))
        assert short < medium < long <= timed
    assert rewards[5607].silver > rewards[2449].silver


def test_reserved_prices_are_not_mixed_with_active_jobs(tmp_path, report, plan):
    """Keep disabled fixed prices and inline fallbacks separate.

    Args:
        tmp_path: Disposable output root.
        report: Shared bonus and one unlinked reward.
        plan: Local assignment table.
    """
    from compile_authored_mission_rules import export_toml

    report["missions"].append({"mission_id": 25, "references": {"limit_id": 55, "logic_id": 71, "bonus_id": 880}})
    report["selected"] += 1
    plan["goals"][2]["ids"].append(25)
    del plan["offers"]["21"]
    result = compile_balance(report, plan)
    output = tmp_path / "overlay"
    export_toml(output, result)
    assert tomllib.loads((output / "rewards.toml").read_text()) == {"rewards": {"900": plan["payouts"]["basic"]}}
    assert tomllib.loads((output / "reserve-rewards.toml").read_text()) == {
        "rewards": {"880": plan["payouts"]["basic"]}
    }
    assert tomllib.loads((output / "reserve-fallback.toml").read_text()) == {
        "by_mission": {"21": plan["payouts"]["short"]}
    }
    assert [rule["mission_id"] for rule in result["rules"]] == [20]


def test_fishing_offer_keeps_the_script_and_requires_one_underwater_action(report, plan):
    """Require the authored radius and a single catch before export.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
    """
    goal = plan["goals"][2]
    goal["radius"] = 0.5
    plan["offers"]["22"] = {"script_id": 751, "time_limit_seconds": 600}
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)
    del goal["counts"]
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["script_id"] == 751
    assert rule["action"] == {"submerged_radius": 0.5, "time_limit_seconds": 600}


@pytest.mark.parametrize("point", ["target", "delivery"])
def test_balance_requires_the_reviewed_waypoint(report, plan, point):
    """Keep the contact fix and preceding client steps separate from the goal.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
        point: Mounted endpoint selected by the author.
    """
    goal = plan["goals"][2]
    goal.update(kind="reach", radius=0.5)
    plan["offers"]["22"] = {"reach_point": point, "correct_contact_height": "delivery", "client_steps": [75]}
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)
    del goal["counts"]
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["client_steps"] == [75]
    assert rule["correct_contact_height"] == "delivery"
    assert rule["action"]["reach"] == {"point": point, "radius": 0.5, "requires_interaction": False}
    del plan["offers"]["22"]["reach_point"]
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)


def test_balance_requires_dialogue_for_a_delivery_offer(report, plan):
    """Distinguish a conversation from a task ready on acceptance.

    Args:
        report: Numeric references for the local profile.
        plan: Local playtest choices.
    """
    plan["offers"]["20"] = {"open_at_delivery": True}
    rule = compile_balance(report, plan)["rules"][0]
    assert rule["action"] == {"speak": True}
    assert rule["open_at_delivery"]
    plan["offers"]["20"] = {"dialogue": True}
    assert compile_balance(report, plan)["rules"][0]["action"] == {"speak": True}
    plan["goals"][0]["kind"] = "deliver"
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)


def test_balance_requires_a_specific_destination_for_transfer(report, plan):
    """Keep the authored destination and source script in a travel job.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
    """
    goal = plan["goals"][2]
    goal["kind"] = "change_scene"
    plan["offers"]["22"] = {"arrival_scene": 19, "script_id": 45}
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)
    del goal["counts"]
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["action"] == {"arrival_scene": 19}
    assert rule["script_id"] == 45
    del plan["offers"]["22"]["script_id"]
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)


def test_balance_requires_the_training_predecessor_and_ride(report, plan):
    """Bind the matching training token without activating an independent ride.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
    """
    goal = plan["goals"][2]
    goal.update(kind="ride_mount")
    del goal["counts"]
    ride = {"item_id": 75, "mount_id": 3}
    offer = plan["offers"]["22"] = {"mount_ride": ride, "script_id": 45}
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)
    offer["automatic_from"] = [{"mission_id": 21, "column": "NextMisID0"}]
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["action"] == {"mount_ride": ride}
    assert rule["automatic_from"] == offer["automatic_from"]
    assert rule["script_id"] == 45


def test_balance_keeps_explicit_walk_admission_and_checked_height(report, plan):
    """Export the one gate that can advance a private walking step.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
    """
    goal = plan["goals"][2]
    goal.update(kind="reach", radius=0.5)
    del goal["counts"]
    offer = plan["offers"]["22"] = {"reach_point": "target", "target_height": 2.5, "script_id": 45}
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)
    offer.update(turn_in_on_move=True, automatic_from=[{"mission_id": 21, "column": "NextMisID1"}])
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["turn_in_on_move"]
    assert rule["action"]["reach"]["target_height"] == 2.5


@pytest.mark.parametrize("stage", [None, 0, 1])
def test_balance_requires_ordinary_level_without_ascension(report, plan, stage):
    """Keep ascension and level objectives distinct.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
        stage: Explicit local ascension tier or no author decision.
    """
    goal = plan["goals"][2]
    del goal["counts"]
    goal.update(kind="reach_level", level=3)
    plan["payouts"]["basic"]["experience"] = 0
    plan["offers"]["22"] = {}
    if stage is not None:
        goal["stage"] = stage
    if stage != 0:
        with pytest.raises(ValueError, match="Unsupported"):
            compile_balance(report, plan)
        return
    assert compile_balance(report, plan)["rules"][-1]["action"] == {"reach_level": 3}
    plan["payouts"]["basic"]["experience"] = 10
    with pytest.raises(ValueError, match="level"):
        compile_balance(report, plan)


def test_balance_requires_one_positive_silver_charge_without_refund(report, plan):
    """Forbid paying and receiving silver on the same handoff.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
    """
    goal = plan["goals"][2]
    goal.update(kind="pay_silver", counts=[8])
    plan["offers"]["22"] = {}
    with pytest.raises(ValueError, match="silver"):
        compile_balance(report, plan)
    plan["payouts"]["basic"]["silver"] = 0
    assert compile_balance(report, plan)["rules"][-1]["action"] == {"pay_silver": 8}
    goal["counts"] = [8, 9]
    with pytest.raises(ValueError, match="Unsupported"):
        compile_balance(report, plan)


@pytest.mark.parametrize("count, enabled", [(2, True), (1, False), (3, False)])
def test_private_defeat_offer(report, plan, count, enabled):
    """Compile the exact reviewed count and reject mismatched private opponents."""
    plan["goals"][2].update(kind="defeat", counts=[count])
    plan["offers"]["22"] = dict(
        turn_in_on_defeat=True,
        defeat_spawn=[{"server_id": 301, "offset": [0, 0]}, {"server_id": 302, "offset": [1, 0]}],
        automatic_from=[{"mission_id": 20, "column": "NextMisID0"}],
        script_id=1069,
    )
    if not enabled:
        with pytest.raises(ValueError, match="Unsupported private defeat"):
            compile_balance(report, plan)
        return
    rule = compile_balance(report, plan)["rules"][-1]
    assert rule["turn_in_on_defeat"]
    assert rule["action"]["loot"]["count"] == 2
    assert rule["action"]["loot"]["per_defeat"] == 1
    assert rule["action"]["loot"]["spawn"] == plan["offers"]["22"]["defeat_spawn"]


@pytest.mark.parametrize("change", ["absent", "unused", "blank", "extra_parameter", "missing_parameter"])
def test_completion_contracts_apply_even_to_reserved_goals(report, plan, change):
    """Reject missing proofs and mismatched parameters before a job becomes playable.

    Args:
        report: Independent mission references.
        plan: Prices including a reserved fishing objective.
        change: Malformed completion condition.
    """
    plan["completion"] = {
        "speak": {"proof": "Visit the recipient."},
        "wait": {"proof": "Reach the deadline.", "required": ["seconds"]},
        "fish": {"proof": "Record each successful catch.", "required": ["counts"]},
    }
    compile_balance(report, plan)
    if change == "absent":
        del plan["completion"]["fish"]
    elif change == "unused":
        plan["completion"]["extra"] = {"proof": "Record the event."}
    elif change == "blank":
        plan["completion"]["fish"]["proof"] = "   "
    elif change == "extra_parameter":
        plan["goals"][2]["seconds"] = 1
    else:
        del plan["goals"][2]["counts"]
    with pytest.raises(ValueError, match="completion"):
        compile_balance(report, plan)


@pytest.mark.parametrize(
    ("kind", "parameters", "diagnostic"),
    [
        ("next_daily_reset", {}, "experience"),
        ("cultivation_rank", {}, "experience"),
        ("progress_threshold", {"percent": 50}, "experience"),
        ("defeat_all_groups", {"counts": [2]}, "groups"),
        ("group_formation", {"min_players": 1}, "players"),
        ("pay_silver", {"counts": [5, 6]}, "Unsupported"),
    ],
)
def test_reserved_goal_keeps_its_economy_and_counter_constraints(report, plan, kind, parameters, diagnostic):
    """Check that the reserve obeys payout and quantity constraints before release.

    Args:
        report: Numeric references for three sample tasks.
        plan: Local playtest choices.
        kind: Type of the intentionally inconsistent reserved goal.
        parameters: Goal-specific settings.
        diagnostic: Expected cause for the rejection.
    """
    goal = plan["goals"][2]
    del goal["counts"]
    goal.update(kind=kind, **parameters)
    if kind == "pay_silver":
        plan["payouts"]["basic"]["silver"] = 0
    with pytest.raises(ValueError, match=diagnostic):
        compile_balance(report, plan)
