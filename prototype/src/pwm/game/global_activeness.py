"""Authored Activeness objectives and daily milestones for the Global lab server."""

import sqlite3
from dataclasses import dataclass

from pwm.game.global_inventory import MAX_ITEM_INTEGER, add_items, positive_item_integer
from pwm.game.global_world_time import reset_hour_override, world_day
from pwm.protocol.global_wire import integer

ACTIVENESS_REQUEST = 10147
ACTIVENESS_CLAIM = 11174
ACTIVENESS_UPDATE = 12695
COUNTER_SLOTS = 73
ACTIVENESS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_activeness (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        day INTEGER NOT NULL,
        defeats INTEGER NOT NULL CHECK (defeats >= 0),
        claimed INTEGER NOT NULL CHECK (claimed IN (0, 1)),
        PRIMARY KEY (character_id, day)
    )
"""
ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_activeness_extra_claims (
        character_id INTEGER NOT NULL,
        day INTEGER NOT NULL,
        claim_id INTEGER NOT NULL CHECK (claim_id BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, day, claim_id),
        FOREIGN KEY (character_id, day) REFERENCES global_activeness (character_id, day) ON DELETE CASCADE
    )
"""


@dataclass(frozen=True)
class ActivityRule:
    activity_id: int
    points: int
    limit: int
    npc_data_id: int | None = None
    mission_id: int | None = None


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

    def day(self, now):
        return world_day(now, hour_utc=self.day_start_hour_utc)

    def progress(self, database, role_id, day):
        row = database.execute(
            """
            SELECT defeats, claimed FROM global_activeness WHERE character_id = ? AND day = ?
        """,
            (role_id, day),
        ).fetchone()
        if row is None:
            return 0, 0
        defeats, claimed = row
        flags = 1 << self.reward.award_index if claimed else 0
        if self.additional_rewards:
            award_indexes = {reward.claim_id: reward.award_index for reward in self.additional_rewards}
            for (claim_id,) in database.execute(
                """
                SELECT claim_id FROM global_activeness_extra_claims WHERE character_id = ? AND day = ?
            """,
                (role_id, day),
            ):
                if claim_id in award_indexes:
                    flags |= 1 << award_indexes[claim_id]
        return defeats, flags

    def points(self, completions):
        """Convert saved objective completions to calendar points."""
        return completions * self.rule.points

    def packet(self, defeats, flags):
        if flags >= 2**31:
            flags -= 2**32
        return (
            integer(1, self.points(defeats))
            + integer(2, flags)
            + b"".join(integer(3, defeats if slot == self.rule.activity_id else 0) for slot in range(COUNTER_SLOTS))
        )

    def award_defeat(self, database, role, day, npc_data_id):
        """Count a matching authored NPC defeat."""
        if npc_data_id == self.rule.npc_data_id:
            return self._award_progress(database, role, day)

    def award_copy_completion(self, database, role, day, mission_id):
        """Count a committed victory for the configured copy mission."""
        if mission_id == self.rule.mission_id:
            return self._award_progress(database, role, day)

    def _award_progress(self, database, role, day):
        """Credit an eligible objective in the caller's combat transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.

        Returns:
            The updated progress packet, or None if the objective cannot count.

        Raises:
            sqlite3.IntegrityError: The eligible objective was not recorded.
        """
        if role["level"] < self.minimum_level:
            return None
        role_id = role["id"]
        defeats, flags = self.progress(database, role_id, day)
        if defeats >= self.rule.limit:
            return None
        if (
            database.execute(
                """
            INSERT INTO global_activeness (character_id, day, defeats, claimed) VALUES (?, ?, 1, 0)
            ON CONFLICT (character_id, day) DO UPDATE SET defeats = defeats + 1
        """,
                (role_id, day),
            ).rowcount
            != 1
        ):
            raise sqlite3.IntegrityError("Activeness objective did not update its progress row")
        return self.packet(defeats + 1, flags)

    def claim_for_payload(self, payload):
        return next(
            (reward for reward in (self.reward, *self.additional_rewards) if payload == integer(1, reward.claim_id)),
            None,
        )

    def claim(self, database, role, day, bag, reward):
        """Grant the milestone and record its claim in one write transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.
            bag: Inventory profile that determines where the reward fits.
            reward: Milestone selected by the request ID.

        Returns:
            Changed bag slots and the updated progress packet, or None
            when the reward is unavailable.

        Raises:
            sqlite3.IntegrityError: The claim was not recorded.
        """
        role_id = role["id"]
        defeats, flags = self.progress(database, role_id, day)
        flag = 1 << reward.award_index
        if role["level"] < self.minimum_level or flags & flag or self.points(defeats) < reward.required_points:
            return None
        slots = add_items(database, role_id, bag, reward.item_id, reward.quantity)
        if slots is None:
            return None
        if reward is self.reward:
            saved = database.execute(
                """
                UPDATE global_activeness SET claimed = 1 WHERE character_id = ? AND day = ?
            """,
                (role_id, day),
            )
        else:
            saved = database.execute(
                """
                INSERT INTO global_activeness_extra_claims (character_id, day, claim_id) VALUES (?, ?, ?)
            """,
                (role_id, day, reward.claim_id),
            )
        if saved.rowcount != 1:
            raise sqlite3.IntegrityError("Activeness milestone claim did not update its progress row")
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
    objective_keys = {"defeat", "copy_completion"}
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
    target_field = "npc_data_id" if objective == "defeat" else "mission_id"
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
