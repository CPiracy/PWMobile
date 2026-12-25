"""Shared validation and date-based admission for recurring token exchanges."""

from datetime import date, datetime, timezone
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import Amount, Area, Balance, Id, ItemAmount


class TradePolicy(Model):
    """Explicit local decisions for the unknown economy and activity schedule."""

    epoch_utc: date
    calendar: Literal["utc_midnight", "world_day"] = "utc_midnight"
    variant_selection: Literal["daily_rotation"]
    max_daily_starts: Literal[1]
    max_active_chains: Literal[1]
    initial_token: Literal["grant_on_accept"]
    token_order: Literal["reviewed_catalog_candidates"]
    final_token: Literal["consume"]
    start_cost_silver: Literal[0]
    payout: Literal["balance_nominal"]

    @field_validator("epoch_utc", mode="before")
    @classmethod
    def parse_epoch(cls, value):
        """Read a canonical JSON date while retaining native TOML dates.

        Args:
            value: Date from the authored rotation policy.

        Returns:
            The rotation's date anchor.

        Raises:
            ValueError: A textual date is invalid or noncanonical.
        """
        if isinstance(value, str):
            epoch = date.fromisoformat(value)
            if epoch.isoformat() != value:
                raise ValueError("A trade epoch must be an ISO calendar date")
            return epoch
        return value


class TradeContact(Area):
    """A catalog-verified contact before world and terrain validation."""

    scene_id: Id
    npc_id: Id


class TradePrerequisite(Model):
    """A paid recurring terminal step that admits one ordinary follow-up."""

    model_config = ConfigDict(frozen=True)
    family_id: Id
    mission_id: Id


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
    predecessor_mission_id: Id | None = None
    next_mission_id: Id | None = None
    giver: TradeContact
    recipient: TradeContact
    accept_group: Id
    report_group: Id
    option_group: Id
    accept_lines: list[Id]
    report_lines: list[Id]
    option_lines: list[Id]
    debit: ItemAmount
    grant: ItemAmount | None = None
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


class TradeCycle(Model):
    """Ordered trade variants with a shared daily admission policy."""

    statistics_id: Id
    activity: TradeActivity
    policy: TradePolicy
    variants: list[TradeVariant] = Field(min_length=4, max_length=4)

    @property
    def mission_ids(self):
        """Return the distinct quest IDs provided by the configured rotations."""
        return {step.mission_id for variant in self.variants for step in variant.steps}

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


def entry_offer(plan, role_id, level, now, history=None, *, day=None):
    """Evaluate one role's next candidate without issuing or modifying anything.

    A caller must persist the role receipt and token grant atomically before an
    actual admission; a receipt for an open chain always wins over a later day.
    A world calendar may supply its date. The legacy calculation uses UTC.

    Args:
        plan: Compiled offline exchange plan.
        role_id: Role whose receipt is being evaluated.
        level: Current character level.
        now: Explicit timezone-aware datetime from the server clock.
        history: Last persisted chain receipt for the same role, if any.
        day: Date of the configured world day, or None for the UTC date.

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
    if day is None:
        day = now.astimezone(timezone.utc).date()
    elif type(day) is not date:
        raise ValueError("An exchange calendar requires an exact date")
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
