"""Compile reviewed repeatable NPC exchanges into an offline playtest plan."""

import argparse
from pathlib import Path
from typing import Literal

from compile_quest_balance import BalancePlan

from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_trade_cycle import (
    TradeActivity,
    TradeCycle,
    TradePolicy,
    TradeStep,
    TradeVariant,
)
from pwm.config.mission_trade_cycle import TradeHistory as TradeHistory
from pwm.config.mission_trade_cycle import entry_offer as entry_offer
from pwm.config.mission_trades import read_trade_sources
from pwm.config.profile_fields import ItemAmount


class TradePlan(TradeCycle):
    """Offline-only review artifact; its output cannot be loaded as mission rules."""

    mode: Literal["review_only"] = "review_only"
    runtime_verified: Literal[False] = False
    blockers: list[str] = ["world_route", "actor_presence", "transactional_exchange", "daily_entry_and_receipts"]


def require_source_locales(root):
    """Require Chinese and English contact, activity and item tables.

    The unlock catalog has no English copy in the mounted release. Its
    available locales are compared by the underlying trade source validator.

    Args:
        root: Mounted numeric resource directory.

    Raises:
        ValueError: A mandatory locale table is absent.
    """
    tables = ("MisBase", "MisDictionary", "MisDialog", "NpcAttr", "NpcDialog", "CommonItem", "ActivityInfo")
    directory = root / "UpdateResPackage/ResData"
    for locale in ("CN", "EN"):
        for table in tables:
            if not (directory / locale / "Table" / f"{table}_JD.txt").is_file():
                raise ValueError(f"Missing {locale} {table} source")
    if not (directory / "CN/Table/UnlockNewFunction_JD.txt").is_file():
        raise ValueError("Missing CN UnlockNewFunction source")


def prepare_variant(first, rows, tokens, goals, payouts, policy):
    """Convert a reviewed variant to atomic token operations and exact payouts.

    Args:
        first: Root mission ID of the variant.
        rows: Ordered reviewed source steps for the variant.
        tokens: Shared reviewed item candidate order.
        goals: Authored mission goal mapping by ID.
        payouts: Existing nominal reward definitions by name.
        policy: Explicit local exchange policy.

    Returns:
        Typed variant with a proposed start grant and calculated reward totals.

    Raises:
        ValueError: A source receipt, item candidate, goal or payout is incompatible.
    """
    steps = []
    for index, row in enumerate(rows):
        key = row["mission_id"]
        previous = rows[index - 1]["mission_id"] if index else None
        successor = rows[index + 1]["mission_id"] if index + 1 < len(tokens) else None
        output = tokens[index + 1] if successor is not None else None
        if (
            row["predecessor_mission_id"] != previous
            or row["next_mission_id"] != successor
            or row["receipt_input"] != index
            or row["receipt_output"] != (index + 1 if successor is not None else None)
            or row["catalog_input_candidate"] != tokens[index]
            or row["catalog_output_candidate"] != output
        ):
            raise ValueError(f"Inconsistent exchange stage {key}")
        goal = goals.get(key)
        kind = "exchange" if successor is not None else "speak"
        if goal is None or goal.kind != kind or goal.model_fields_set - {"kind", "pay", "ids"}:
            raise ValueError(f"Missing or incompatible authored goal {key}")
        reward = payouts.get(goal.pay)
        if reward is None or reward.model_dump(exclude_none=True).keys() != {"experience", "silver"}:
            raise ValueError(f"Unsupported authored exchange payout for {key}")
        facts = {
            name: row[name]
            for name in (
                "mission_id",
                "logic_id",
                "limit_id",
                "predecessor_mission_id",
                "next_mission_id",
                "giver",
                "recipient",
                "accept_group",
                "report_group",
                "option_group",
                "accept_lines",
                "report_lines",
                "option_lines",
            )
        }
        status = (
            "cross_scene_unverified"
            if row["giver"]["scene_id"] != row["recipient"]["scene_id"]
            else "in_scene_unverified"
        )
        steps.append(
            TradeStep(
                **facts,
                debit=ItemAmount(item_id=tokens[index], quantity=1),
                grant=ItemAmount(item_id=output, quantity=1) if output is not None else None,
                payout_name=goal.pay,
                experience=reward.experience,
                silver=reward.silver,
                route_status=status,
            )
        )
    return TradeVariant(
        root_mission_id=first,
        start_grant=ItemAmount(item_id=tokens[0], quantity=1),
        start_cost_silver=policy.start_cost_silver,
        steps=steps,
        total_experience=sum(step.experience for step in steps),
        total_silver=sum(step.silver for step in steps),
    )


def prepare_trade_plan(root, goals, payouts, policy, *, catalog=None):
    """Bind existing reviewed exchanges and authored balance into a single plan.

    Item identities originate in the reviewed candidate sequence. The local
    rule chooses one token per candidate, rather than deriving exchanges from
    presentation text or granting any preview reward. Numeric sort order and
    membership provide an independent consistency check.

    Args:
        root: Mounted numeric resource directory.
        goals: Mission ID to existing authored balance goal mapping.
        payouts: Existing nominal reward definitions by name.
        policy: Explicit local choices for previously unverified mechanics.
        catalog: Previously validated mission links, when available.

    Returns:
        Typed, offline-only plan for all four independent ten-step variants.

    Raises:
        ValueError: Missing, incompatible or incomplete evidence or balance.
    """
    require_source_locales(root)
    seeds = {key for key, goal in goals.items() if goal.kind == "exchange"}
    source = read_trade_sources(root, seeds, catalog=catalog)
    roots = sorted(source)
    if len(roots) != 4 or any(source[key].get("reason") is not None for key in roots):
        raise ValueError("The local rotation requires all four reviewed exchange variants")
    reference = source[roots[0]]
    first_steps = reference["steps"]
    tokens = [step["catalog_input_candidate"] for step in first_steps]
    if len(tokens) != 10 or any(type(token) is not int or token <= 0 for token in tokens) or len(set(tokens)) != 10:
        raise ValueError("Every exchange stage requires exactly one distinct reviewed item candidate")
    item_rows = localized_rows(root, "CommonItem", set(tokens), ("SortId",), canonical_integers=True)
    item_order = [int(item_rows[token]["SortId"]) for token in tokens]
    if item_order != sorted(set(item_order)):
        raise ValueError("Reviewed exchange item order disagrees with catalog sort order")
    if reference.get("activity") is None:
        raise ValueError("Missing reviewed activity admission")
    activity = TradeActivity.model_validate(reference["activity"])
    variants = []
    for first in roots:
        series = source[first]
        if (
            series["equivalent_roots"] != roots
            or series["activity"] != reference["activity"]
            or series["statistics_id"] != reference["statistics_id"]
            or series["item_candidate_source"] != "reviewed_catalog_items"
            or series["receipt_source"] != "authored_stage"
            or series["source_price"] is not None
            or len(series["steps"]) != len(tokens)
        ):
            raise ValueError(f"Incompatible reviewed exchange variant {first}")
        variants.append(prepare_variant(first, series["steps"], tokens, goals, payouts, policy))
    exchanged = {step.mission_id for variant in variants for step in variant.steps if step.grant is not None}
    if exchanged != seeds:
        raise ValueError("The reviewed variants do not cover the authored exchange goals exactly")
    return TradePlan(statistics_id=reference["statistics_id"], activity=activity, policy=policy, variants=variants)


def compile_trade_plan(root, balance_path, policy_path, *, catalog=None):
    """Read the existing authored balance and the independent local trade choices.

    Args:
        root: Mounted numeric resource directory.
        balance_path: Existing authored quest-balance document.
        policy_path: Local trade policy document.
        catalog: Previously validated mission links, when available.

    Returns:
        Offline-only typed exchange plan.

    Raises:
        ValueError: Missing or incompatible evidence or conflicting balance.
    """
    balance = BalancePlan.model_validate(read_profile_document(balance_path))
    policy = TradePolicy.model_validate(read_profile_document(policy_path))
    goals = {}
    for goal in balance.goals:
        for key in goal.ids:
            if key in goals:
                raise ValueError(f"Duplicate authored goal {key}")
            goals[key] = goal
    return prepare_trade_plan(root, goals, balance.payouts, policy, catalog=catalog)


def main():
    """Export the prepared plan as JSON without touching gameplay profiles."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Mounted numeric catalog root")
    parser.add_argument("--balance", type=Path, required=True, help="Existing authored quest balance")
    parser.add_argument("--policy", type=Path, required=True, help="Local exchange policy")
    parser.add_argument("--output", type=Path, required=True, help="New offline JSON plan")
    args = parser.parse_args()
    plan = compile_trade_plan(args.root, args.balance, args.policy)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(plan.model_dump_json(indent=2) + "\n")


if __name__ == "__main__":
    main()
