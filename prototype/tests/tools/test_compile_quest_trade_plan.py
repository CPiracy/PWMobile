"""Exercise the offline exchange compiler and its proposed entry contract."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import compile_quest_trade_plan as trades
import pytest
from compile_quest_balance import Goal
from pydantic import ValidationError

from pwm.config.mission_rules import FallbackReward

POLICY = Path(__file__).parents[2] / "config/acceptance/quest-trade-plan.toml"


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    """Use a synthetic reviewed source boundary and localized item membership."""
    tokens = list(range(501, 511))
    roots = [31, 51, 71, 91]
    contacts = [
        {"scene_id": 4 + (index % 2), "npc_id": index + 500, "position": [float(index), 0.0, 3.0], "radius": 2.0}
        for index in range(10)
    ]
    activity = {
        "source": "reviewed_activity_reference",
        "activity_id": 333,
        "activity_type": 26,
        "entry_rule_id": 2,
        "unlock_function_id": 4,
        "minimum_level": 25,
        "solo": True,
    }
    source = {}
    goals = {}
    for first in roots:
        steps = []
        for index in range(10):
            key = first + index
            successor = key + 1 if index < 9 else None
            steps.append(
                {
                    "mission_id": key,
                    "logic_id": index + 11,
                    "limit_id": key,
                    "giver": contacts[index],
                    "recipient": contacts[(index + 1) % 10],
                    "accept_group": 1000 + key,
                    "report_group": 2000 + key,
                    "option_group": 3000 + key,
                    "accept_lines": [10000 + key],
                    "report_lines": [20000 + key],
                    "option_lines": [30000 + key],
                    "next_mission_id": successor,
                    "predecessor_mission_id": key - 1 if index else None,
                    "receipt_input": index,
                    "receipt_output": index + 1 if successor else None,
                    "catalog_input_candidate": tokens[index],
                    "catalog_output_candidate": tokens[index + 1] if successor else None,
                }
            )
            goals[key] = Goal(kind="exchange" if successor else "speak", pay="task" if successor else "end", ids=[key])
        source[first] = {
            "reason": None,
            "activity": activity,
            "statistics_id": 987,
            "source_price": None,
            "receipt_source": "authored_stage",
            "item_candidate_source": "reviewed_catalog_items",
            "equivalent_roots": roots,
            "steps": steps,
        }
    for locale in ("CN", "EN"):
        directory = tmp_path / "UpdateResPackage/ResData" / locale / "Table"
        directory.mkdir(parents=True)
        for table in (
            "MisBase",
            "MisDictionary",
            "MisDialog",
            "NpcAttr",
            "NpcDialog",
            "ActivityInfo",
            "UnlockNewFunction",
        ):
            (directory / f"{table}_JD.txt").write_text("Id\n", encoding="utf-8")
        (directory / "CommonItem_JD.txt").write_text(
            "Id\tSortId\n" + "".join(f"{key}\t{index + 1}\n" for index, key in enumerate(tokens)), encoding="utf-8"
        )
    monkeypatch.setattr(trades, "read_trade_sources", lambda root, ids, catalog=None: source)
    policy = trades.TradePolicy.model_validate(trades.read_profile_document(POLICY))
    payouts = {"task": FallbackReward(experience=4, silver=6), "end": FallbackReward(experience=5, silver=8)}
    return tmp_path, source, goals, payouts, policy


def compile_plan(inputs):
    """Compile an isolated synthetic source with authored payout references."""
    root, _, goals, payouts, policy = inputs
    return trades.prepare_trade_plan(root, goals, payouts, policy)


def test_offline_review_requires_an_explicit_distinct_exchange_contract(inputs):
    """Keep the plan and all its blockers out of the server economy."""
    from pwm.config.mission_trade_cycle import TradeCycle, entry_offer

    plan = compile_plan(inputs)
    with pytest.raises(ValueError):
        TradeCycle.model_validate(plan.model_dump())
    contract = TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))
    assert entry_offer(contract, 7, 25, datetime(2026, 1, 1, tzinfo=timezone.utc)).root_mission_id == 31


def test_exact_inventory_flow_and_nominal_payout(inputs):
    """Produce 40 executable-shaped records without admitting them to runtime."""
    plan = compile_plan(inputs)
    assert plan.mode == "review_only"
    assert not plan.runtime_verified
    assert [variant.root_mission_id for variant in plan.variants] == [31, 51, 71, 91]
    for variant in plan.variants:
        assert len(variant.steps) == 10
        assert variant.start_grant.item_id == 501
        assert variant.start_grant.quantity == 1
        assert variant.start_cost_silver == 0
        assert variant.steps[0].debit.item_id == 501
        assert variant.steps[-1].debit.item_id == 510
        assert variant.steps[-1].grant is None
        assert [(a.grant, b.debit) for a, b in zip(variant.steps, variant.steps[1:]) if a.grant != b.debit] == []
        assert all(step.debit.quantity == 1 for step in variant.steps)
        assert all(step.route_status == "cross_scene_unverified" for step in variant.steps)
        assert variant.total_experience == 41
        assert variant.total_silver == 62
    assert trades.TradePlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    "mutation", ["missing", "wrong_candidate", "wrong_order", "different_variant", "wrong_goal", "item_payout"]
)
def test_source_and_author_balance_conflicts_fail_closed(inputs, mutation):
    """A partial family or conflicting token, order or reward fails compilation."""
    root, source, goals, payouts, _ = inputs
    item_file = root / "UpdateResPackage/ResData/EN/Table/CommonItem_JD.txt"
    if mutation == "missing":
        item_file.write_text(item_file.read_text().replace("503\t3\n", ""), encoding="utf-8")
    elif mutation == "wrong_candidate":
        source[31]["steps"][0]["catalog_output_candidate"] = 509
    elif mutation == "wrong_order":
        source[31]["steps"][1]["receipt_input"] = 3
    elif mutation == "different_variant":
        source[51]["steps"][0]["logic_id"] += 50
    elif mutation == "wrong_goal":
        goals[31] = Goal(kind="speak", pay="task", ids=[31])
    elif mutation == "item_payout":
        payouts["task"] = FallbackReward(experience=4, silver=6, items=[{"item_id": 501, "quantity": 1}])
    with pytest.raises(ValueError):
        compile_plan(inputs)


def test_requires_both_cn_and_en_membership(inputs):
    """A missing Chinese item catalog cannot be replaced by English alone."""
    root, *_ = inputs
    (root / "UpdateResPackage/ResData/CN/Table/CommonItem_JD.txt").unlink()
    with pytest.raises(ValueError):
        compile_plan(inputs)


def test_policy_refuses_nonlocal_variants_and_costs(inputs):
    """Reject additional fees and unsupported choices instead of inventing a rule."""
    policy = inputs[-1]
    for patch in ({"start_cost_silver": 1}, {"max_daily_starts": 2}, {"variant_selection": "random"}):
        with pytest.raises(ValidationError):
            trades.TradePolicy.model_validate(policy.model_dump() | patch)


def test_rotation_is_daily_and_active_role_survives_reconnection(inputs):
    """An active entry has precedence over the changing day and other roles."""
    plan = compile_plan(inputs)
    now = datetime.combine(plan.policy.epoch_utc, datetime.min.time(), timezone.utc)
    assert [trades.entry_offer(plan, 1, 25, now + timedelta(days=day)).root_mission_id for day in range(5)] == [
        31,
        51,
        71,
        91,
        31,
    ]
    assert trades.entry_offer(plan, 1, 24, now).kind == "level_required"
    active = trades.TradeHistory(role_id=1, start_day=now.date(), root_mission_id=31, next_mission_id=33)
    assert trades.entry_offer(plan, 1, 25, now, active).kind == "resume"
    advanced = trades.entry_offer(plan, 1, 25, now + timedelta(days=2), active)
    assert (advanced.kind, advanced.root_mission_id, advanced.next_mission_id) == ("resume", 31, 33)
    with pytest.raises(ValueError):
        trades.entry_offer(plan, 2, 25, now, active)
    assert trades.entry_offer(plan, 2, 25, now + timedelta(days=1)).root_mission_id == 51
    closed = active.model_copy(update={"next_mission_id": None})
    assert trades.entry_offer(plan, 1, 25, now, closed).kind == "daily_limit"
    assert trades.entry_offer(plan, 1, 25, now + timedelta(days=1), closed).root_mission_id == 51


def test_inconsistent_persisted_history_refuses_entry(inputs):
    """An impossible saved root or successor cannot lead to a new start."""
    plan = compile_plan(inputs)
    now = datetime.combine(plan.policy.epoch_utc, datetime.min.time(), timezone.utc)
    history = trades.TradeHistory(role_id=1, start_day=now.date(), root_mission_id=31, next_mission_id=53)
    with pytest.raises(ValueError):
        trades.entry_offer(plan, 1, 25, now, history)
    with pytest.raises(ValueError):
        trades.entry_offer(plan, 1, 25, now.replace(tzinfo=None))


def test_unlock_metadata_uses_available_locales(inputs):
    """The untranslated unlock table is not required in the English CDN."""
    root, *_ = inputs
    (root / "UpdateResPackage/ResData/EN/Table/UnlockNewFunction_JD.txt").unlink()
    assert len(compile_plan(inputs).variants) == 4


@pytest.mark.parametrize(
    "conflict", ["duplicate_root", "wrong_debit", "nonterminal_consume", "wrong_total", "wrong_route"]
)
def test_exported_plan_rechecks_chain_invariants(inputs, conflict):
    """The typed artifact rejects an altered balance or broken token chain on reload."""
    document = compile_plan(inputs).model_dump()
    first, second = document["variants"][:2]
    if conflict == "duplicate_root":
        second["root_mission_id"] = first["root_mission_id"]
    elif conflict == "wrong_debit":
        first["steps"][2]["debit"]["item_id"] = 507
    elif conflict == "nonterminal_consume":
        first["steps"][1]["grant"] = None
    elif conflict == "wrong_total":
        first["total_silver"] += 1
    else:
        first["steps"][0]["route_status"] = "in_scene_unverified"
    with pytest.raises(ValueError):
        trades.TradePlan.model_validate(document)


def test_day_boundary_uses_utc_and_never_resets_a_live_chain(inputs):
    """A different timezone representation cannot create a second daily entry."""
    plan = compile_plan(inputs)
    now = datetime.combine(plan.policy.epoch_utc, datetime.min.time(), timezone.utc)
    late = now + timedelta(hours=23, minutes=59)
    early = late.astimezone(timezone(timedelta(hours=2)))
    assert early.date() != late.date()
    history = trades.TradeHistory(role_id=1, start_day=now.date(), root_mission_id=31, next_mission_id=None)
    assert trades.entry_offer(plan, 1, 25, early, history).kind == "daily_limit"
    tomorrow = late + timedelta(minutes=2)
    assert trades.entry_offer(plan, 1, 25, tomorrow, history).root_mission_id == 51
