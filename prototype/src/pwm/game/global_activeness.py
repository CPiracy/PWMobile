"""Authored Activeness objectives and daily milestones for the Global lab server."""

from dataclasses import dataclass

from pwm.config.progress import ChatEnergy
from pwm.db import activeness as store
from pwm.db import chat_energy
from pwm.db.activeness import ACTIVENESS_SCHEMA as ACTIVENESS_SCHEMA
from pwm.db.activeness import ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA as ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA
from pwm.game.global_inventory import MAX_ITEM_INTEGER, add_items, positive_item_integer
from pwm.game.global_world_time import reset_hour_override, world_day
from pwm.protocol.catalog import command_type

ACTIVENESS_REQUEST = 10147
ACTIVENESS_CLAIM = 11174
ACTIVENESS_UPDATE = 12695
COUNTER_SLOTS = 73


@dataclass(frozen=True)
class ActivityRule:
    activity_id: int
    points: int
    limit: int
    npc_data_id: int | None = None
    mission_id: int | None = None
    scene_class: int | None = None


@dataclass(frozen=True)
class Milestone:
    claim_id: int
    award_index: int
    required_points: int
    item_id: int
    quantity: int


@dataclass(frozen=True)
class Activeness:
    day_start_hour_utc: int | None
    minimum_level: int
    rule: ActivityRule
    reward: Milestone
    additional_rewards: tuple[Milestone, ...]
    chat_energy: ChatEnergy | None = None

    def day(self, now):
        return world_day(now, hour_utc=self.day_start_hour_utc)

    def progress(self, database, role_id, day):
        """Read the completion count and visible reward flags for the selected world day."""
        row = store.daily_progress(database, role_id, day)
        if row is None:
            return 0, 0
        defeats, claimed = row
        flags = 1 << self.reward.award_index if claimed else 0
        if self.additional_rewards:
            award_indexes = {reward.claim_id: reward.award_index for reward in self.additional_rewards}
            for claim_id in store.extra_claims(database, role_id, day):
                if claim_id in award_indexes:
                    flags |= 1 << award_indexes[claim_id]
        return defeats, flags

    def points(self, completions):
        """Convert saved objective completions to calendar points."""
        return completions * self.rule.points

    def packet(self, defeats, flags):
        """Encode progress and the signed bit mask for the active milestone track.

        Args:
            defeats: Number of qualifying completions in the active period.
            flags: Unsigned bit mask of milestones already claimed.

        Returns:
            Serialized activeness counters and claim status.
        """
        if flags >= 2**31:
            flags -= 2**32
        counters = [defeats if slot == self.rule.activity_id else 0 for slot in range(COUNTER_SLOTS)]
        return command_type(ACTIVENESS_UPDATE)(f1=self.points(defeats), f2=flags, f3=counters).SerializeToString()

    def award_defeat(self, database, role, day, npc_data_id):
        """Count a matching authored NPC defeat."""
        if npc_data_id == self.rule.npc_data_id:
            return self._award_progress(database, role, day)

    def award_copy_completion(self, database, role, day, mission_id):
        """Count a committed victory for the configured copy mission."""
        if mission_id == self.rule.mission_id:
            return self._award_progress(database, role, day)

    def award_solo_admission(self, database, role, day, scene_class):
        """Count an accepted solo entry in the same transaction as the arrival."""
        if scene_class == self.rule.scene_class:
            return self._award_progress(database, role, day)

    def _award_progress(self, database, role, day):
        """Credit an eligible objective in the caller's write transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.

        Returns:
            The updated progress packet, or None if the objective cannot count.

        Raises:
            pwm.db.errors.IntegrityError: The eligible objective was not recorded.
        """
        if role["level"] < self.minimum_level:
            return None
        role_id = role["id"]
        defeats, flags = self.progress(database, role_id, day)
        if defeats >= self.rule.limit:
            return None
        store.increment(database, role_id, day)
        if self.chat_energy is not None and self.chat_energy.per_activity_point:
            amount = self.rule.points * self.chat_energy.per_activity_point
            chat_energy.credit(database, role_id, min(amount, self.chat_energy.limit), limit=self.chat_energy.limit)
        return self.packet(defeats + 1, flags)

    def claim_by_id(self, claim_id):
        """Find a claim in the primary and additional reward definitions.

        Args:
            claim_id: Claim identifier from the client.

        Returns:
            The matching reward, or None if this profile has no such milestone.
        """
        return next(
            (reward for reward in (self.reward, *self.additional_rewards) if claim_id == reward.claim_id),
            None,
        )

    def claim(self, database, role, day, bag, reward, *, grant=add_items):
        """Grant the milestone and record its claim in one write transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.
            bag: Inventory profile that determines where the reward fits.
            reward: Milestone selected by the request ID.
            grant: Deliver the item in the claim transaction.

        Returns:
            Changed bag slots and the updated progress packet, or None
            when the reward is unavailable.

        Raises:
            pwm.db.errors.IntegrityError: The claim was not recorded.
        """
        role_id = role["id"]
        defeats, flags = self.progress(database, role_id, day)
        flag = 1 << reward.award_index
        if role["level"] < self.minimum_level or flags & flag or self.points(defeats) < reward.required_points:
            return None
        slots = grant(database, role_id, bag, reward.item_id, reward.quantity)
        if slots is None:
            return None
        store.claim(database, role_id, day, None if reward is self.reward else reward.claim_id)
        return slots, self.packet(defeats, flags | flag)


def parse_milestone(config, bag, max_points, *, legacy=False):
    fields = Milestone.__dataclass_fields__.keys()
    if legacy:
        fields = fields - {"claim_id"}
    if not isinstance(config, dict) or config.keys() != fields:
        raise ValueError("Invalid Activeness milestone")
    index = config["award_index"]
    claim_id = index if legacy else config["claim_id"]
    if (
        type(index) is not int
        or not 0 <= index <= 31
        or type(claim_id) is not int
        or not 0 <= claim_id <= MAX_ITEM_INTEGER
        or not all(positive_item_integer(config[key]) for key in ("required_points", "item_id", "quantity"))
        or config["item_id"] not in bag.items
        or config["required_points"] > max_points
    ):
        raise ValueError("Invalid Activeness milestone")
    return Milestone(**(config | {"claim_id": claim_id}))


def parse_activeness(config, bag):
    if config is None:
        return None
    required = {"minimum_level", "reward"}
    targets = {"defeat": "npc_data_id", "copy_completion": "mission_id", "solo_admission": "scene_class"}
    objective_keys = set(targets)
    if (
        not isinstance(config, dict)
        or config.keys() - (objective_keys | {"additional_rewards", "day_start_hour_utc"}) != required
        or len(config.keys() & objective_keys) != 1
        or bag is None
    ):
        raise ValueError("Activeness requires a backpack, one objective and a milestone")
    hour, level = reset_hour_override(config), config["minimum_level"]
    if not positive_item_integer(level):
        raise ValueError("Invalid Activeness day boundary or level")
    (objective,) = config.keys() & objective_keys
    rule, milestone = config[objective], config["reward"]
    target_field = targets[objective]
    if (
        not isinstance(rule, dict)
        or rule.keys() != {target_field, "activity_id", "points", "limit"}
        or not all(positive_item_integer(n) for n in rule.values())
        or rule["activity_id"] >= COUNTER_SLOTS
        or not positive_item_integer(rule["points"] * rule["limit"])
    ):
        raise ValueError("Invalid Activeness objective")
    max_points = rule["points"] * rule["limit"]
    reward = parse_milestone(milestone, bag, max_points, legacy=True)
    supplemental = config.get("additional_rewards", [])
    if not isinstance(supplemental, list):
        raise ValueError("Additional Activeness milestones must be a list")
    additional = tuple(parse_milestone(entry, bag, max_points) for entry in supplemental)
    rewards = (reward, *additional)
    if len({entry.claim_id for entry in rewards}) != len(rewards) or len(
        {entry.award_index for entry in rewards}
    ) != len(rewards):
        raise ValueError("Activeness milestone claim IDs and award indexes must be unique")
    return Activeness(hour, level, ActivityRule(**rule), reward, additional)
