"""Compile reviewed repeatable NPC exchanges into an offline playtest plan."""

import argparse
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from compile_quest_balance import BalancePlan
from pydantic import Field, model_validator

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import localized_rows
from pwm.config.mission_trades import read_trade_sources
from pwm.config.profile_fields import Amount, Area, Balance, Id, ItemAmount


class TradePolicy(Model):
    """Explicit local decisions for the unknown economy and activity schedule."""

    epoch_utc: date
    variant_selection: Literal["daily_rotation"]
    max_daily_starts: Literal[1]
    max_active_chains: Literal[1]
    initial_token: Literal["grant_on_accept"]
    token_order: Literal["reviewed_catalog_candidates"]
    final_token: Literal["consume"]
    start_cost_silver: Literal[0]
    payout: Literal["balance_nominal"]


class TradeContact(Area):
    """A catalog-verified contact before world and terrain validation."""

    scene_id: Id
    npc_id: Id


class TradeActivity(Model):
    """Independent numeric activity and admission metadata from the catalog."""

    source: Literal["reviewed_activity_reference"]
    activity_id: Id
    activity_type: Id
    entry_rule_id: Id
    unlock_function_id: Id
    minimum_level: Id
    solo: Literal[True]


class TradeStep(Model):
    """One proposed atomic token operation, conditioned on an exact NPC report."""

    mission_id: Id
    logic_id: Id
    limit_id: Id
    predecessor_mission_id: Id | None
    next_mission_id: Id | None
    giver: TradeContact
    recipient: TradeContact
    accept_group: Id
    report_group: Id
    option_group: Id
    accept_lines: list[Id]
    report_lines: list[Id]
    option_lines: list[Id]
    debit: ItemAmount
    grant: ItemAmount | None
    payout_name: str
    experience: Balance
    silver: Balance
    route_status: Literal["cross_scene_unverified", "in_scene_unverified"]

    @model_validator(mode="after")
    def verify_operation(self):
        """Retain one-token operations and mark the physical route unverified.

        Returns:
            Validated step.

        Raises:
            ValueError: Quantity or route type contradicts the local contract.
        """
        cross_scene = self.giver.scene_id != self.recipient.scene_id
        if (
            cross_scene != (self.route_status == "cross_scene_unverified")
            or self.debit.quantity != 1
            or (self.grant is not None and (self.grant.quantity != 1 or self.grant == self.debit))
        ):
            raise ValueError(f"Invalid exchange operation {self.mission_id}")
        return self


class TradeVariant(Model):
    """A single independent chain with one initial token and its total payout."""

    root_mission_id: Id
    start_grant: ItemAmount
    start_cost_silver: Literal[0]
    steps: list[TradeStep] = Field(min_length=10, max_length=10)
    total_experience: Balance
    total_silver: Balance

    @model_validator(mode="after")
    def verify_chain(self):
        """Retain a complete, closed contact route and continuous token chain.

        Returns:
            Validated variant.

        Raises:
            ValueError: The route, tokens, links or nominal totals disagree.
        """
        steps = self.steps
        first, final = steps[0], steps[-1]
        if (
            first.mission_id != self.root_mission_id
            or first.predecessor_mission_id is not None
            or final.next_mission_id is not None
            or final.grant is not None
            or final.recipient != first.giver
            or self.start_grant != first.debit
            or len({step.mission_id for step in steps}) != len(steps)
            or len({step.debit.item_id for step in steps}) != len(steps)
            or self.total_experience != sum(step.experience for step in steps)
            or self.total_silver != sum(step.silver for step in steps)
            or any(
                previous.next_mission_id != following.mission_id
                or following.predecessor_mission_id != previous.mission_id
                or previous.grant != following.debit
                or previous.recipient != following.giver
                for previous, following in zip(steps, steps[1:])
            )
        ):
            raise ValueError(f"Noncontinuous or incorrectly priced exchange chain {self.root_mission_id}")
        return self


class TradePlan(Model):
    """Offline-only review artifact; its output cannot be loaded as mission rules."""

    mode: Literal["review_only"] = "review_only"
    runtime_verified: Literal[False] = False
    statistics_id: Id
    activity: TradeActivity
    policy: TradePolicy
    variants: list[TradeVariant] = Field(min_length=4, max_length=4)
    blockers: list[str] = ["world_route", "actor_presence", "transactional_exchange", "daily_entry_and_receipts"]

    @model_validator(mode="after")
    def verify_variants(self):
        """Keep the four variants distinct and mechanically equivalent.

        Returns:
            Validated offline plan suitable for inspecting a round trip.

        Raises:
            ValueError: The roots, mission IDs or shared mechanics disagree.
        """
        roots = [variant.root_mission_id for variant in self.variants]
        steps = [step for variant in self.variants for step in variant.steps]
        signature = tuple(
            (step.logic_id, step.giver, step.recipient, step.debit, step.grant) for step in self.variants[0].steps
        )
        if (
            roots != sorted(set(roots))
            or len({step.mission_id for step in steps}) != len(steps)
            or any(
                tuple((step.logic_id, step.giver, step.recipient, step.debit, step.grant) for step in variant.steps)
                != signature
                for variant in self.variants[1:]
            )
        ):
            raise ValueError("The exchange variants are not a distinct, ordered equivalent family")
        return self


class TradeHistory(Model):
    """One persisted role's admission receipt, with None marking a closed chain."""

    role_id: Amount
    start_day: date
    root_mission_id: Id
    next_mission_id: Id | None


class EntryOffer(Model):
    """Offline admission decision for a future transaction, never a game grant."""

    kind: Literal["start_candidate", "resume", "daily_limit", "level_required"]
    root_mission_id: Id | None = None
    next_mission_id: Id | None = None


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


def entry_offer(plan, role_id, level, now, history=None):
    """Evaluate one role's next candidate without issuing or modifying anything.

    A caller must persist the role receipt and token grant atomically before an
    actual admission; a receipt for an open chain always wins over a later day.
    The fixed UTC calendar makes the selection independent of process restarts.

    Args:
        plan: Compiled offline exchange plan.
        role_id: Role whose receipt is being evaluated.
        level: Current character level.
        now: Explicit timezone-aware datetime from the server clock.
        history: Last persisted chain receipt for the same role, if any.

    Returns:
        Proposed start, resumed chain or applicable refusal.

    Raises:
        ValueError: Invalid clock or inconsistent persisted role receipt.
    """
    if (
        type(role_id) is not int
        or role_id <= 0
        or type(level) is not int
        or level <= 0
        or not isinstance(now, datetime)
        or now.utcoffset() is None
    ):
        raise ValueError("Exchange entries require an exact role, level and timezone-aware clock")
    day = now.astimezone(timezone.utc).date()
    variants = plan.variants
    if history is not None:
        prior = variants[(history.start_day - plan.policy.epoch_utc).days % len(variants)]
        if (
            history.role_id != role_id
            or history.start_day > day
            or history.root_mission_id != prior.root_mission_id
            or (
                history.next_mission_id is not None
                and history.next_mission_id not in {step.mission_id for step in prior.steps}
            )
        ):
            raise ValueError("Inconsistent persisted exchange receipt")
        if history.next_mission_id is not None:
            return EntryOffer(
                kind="resume", root_mission_id=prior.root_mission_id, next_mission_id=history.next_mission_id
            )
        if history.start_day == day:
            return EntryOffer(kind="daily_limit")
    if level < plan.activity.minimum_level:
        return EntryOffer(kind="level_required")
    selected = variants[(day - plan.policy.epoch_utc).days % len(variants)]
    return EntryOffer(
        kind="start_candidate", root_mission_id=selected.root_mission_id, next_mission_id=selected.root_mission_id
    )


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
