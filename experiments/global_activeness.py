"""Combat-earned Activeness and a daily milestone from Global tables."""

from dataclasses import dataclass
import sqlite3

from global_inventory import add_items, positive_item_integer
from global_wire import integer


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


@dataclass(frozen=True)
class DefeatRule:
    npc_data_id: int
    activity_id: int
    points: int
    limit: int


@dataclass(frozen=True)
class Milestone:
    award_index: int
    required_points: int
    item_id: int
    quantity: int


@dataclass(frozen=True)
class Activeness:
    day_start_hour_utc: int
    minimum_level: int
    defeat: DefeatRule
    reward: Milestone

    def day(self, now):
        return (int(now) - self.day_start_hour_utc * 3600) // 86400

    def progress(self, database, role_id, day):
        row = database.execute("""
            SELECT defeats, claimed FROM global_activeness WHERE character_id = ? AND day = ?
        """, (role_id, day)).fetchone()
        return tuple(row) if row is not None else (0, 0)

    def packet(self, defeats, claimed):
        flags = 1 << self.reward.award_index if claimed else 0
        if flags == 2**31:
            flags = -flags
        return (integer(1, defeats * self.defeat.points) + integer(2, flags)
                + b"".join(integer(3, defeats if slot == self.defeat.activity_id else 0)
                           for slot in range(COUNTER_SLOTS)))

    def award_defeat(self, database, role, day, npc_data_id):
        """Count an eligible defeat within the caller's combat transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.
            npc_data_id: Template ID of the defeated NPC.

        Returns:
            The updated progress packet, or None if no defeat counts.

        Raises:
            sqlite3.IntegrityError: The eligible defeat was not recorded.
        """
        if npc_data_id != self.defeat.npc_data_id or role["level"] < self.minimum_level:
            return None
        role_id = role["id"]
        defeats, claimed = self.progress(database, role_id, day)
        if defeats >= self.defeat.limit:
            return None
        if database.execute("""
            INSERT INTO global_activeness (character_id, day, defeats, claimed) VALUES (?, ?, 1, 0)
            ON CONFLICT (character_id, day) DO UPDATE SET defeats = defeats + 1
        """, (role_id, day)).rowcount != 1:
            raise sqlite3.IntegrityError("Activeness defeat did not update its progress row")
        return self.packet(defeats + 1, claimed)

    def claim(self, database, role, day, bag):
        """Grant the milestone and record its claim in one write transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored character attributes.
            day: Activeness day used to read and update progress.
            bag: Inventory profile that determines where the reward fits.

        Returns:
            Changed bag slots and the updated progress packet, or None
            when the reward is unavailable.

        Raises:
            sqlite3.IntegrityError: The claim was not recorded.
        """
        role_id = role["id"]
        defeats, claimed = self.progress(database, role_id, day)
        if role["level"] < self.minimum_level or claimed or defeats * self.defeat.points < self.reward.required_points:
            return None
        slots = add_items(database, role_id, bag, self.reward.item_id, self.reward.quantity)
        if slots is None:
            return None
        saved = database.execute("""
            UPDATE global_activeness SET claimed = 1 WHERE character_id = ? AND day = ?
        """, (role_id, day))
        if saved.rowcount != 1:
            raise sqlite3.IntegrityError("Activeness milestone claim did not update its progress row")
        return slots, self.packet(defeats, True)


def parse_activeness(config, bag):
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != Activeness.__dataclass_fields__.keys() or bag is None:
        raise ValueError("Activeness requires a backpack, a day boundary, a defeat rule and a milestone")
    hour, level = config["day_start_hour_utc"], config["minimum_level"]
    if type(hour) is not int or not 0 <= hour < 24 or not positive_item_integer(level):
        raise ValueError("Invalid Activeness day boundary or level")
    rule, milestone = config["defeat"], config["reward"]
    if (not isinstance(rule, dict) or rule.keys() != DefeatRule.__dataclass_fields__.keys()
            or not all(positive_item_integer(n) for n in rule.values()) or rule["activity_id"] >= COUNTER_SLOTS
            or not positive_item_integer(rule["points"] * rule["limit"])):
        raise ValueError("Invalid Activeness defeat rule")
    if (not isinstance(milestone, dict) or milestone.keys() != Milestone.__dataclass_fields__.keys()
            or type(milestone["award_index"]) is not int or not 0 <= milestone["award_index"] <= 31
            or not all(positive_item_integer(milestone[key]) for key in ("required_points", "item_id", "quantity"))
            or milestone["item_id"] not in bag.items or milestone["required_points"] > rule["points"] * rule["limit"]):
        raise ValueError("Invalid Activeness milestone")
    return Activeness(hour, level, DefeatRule(**rule), Milestone(**milestone))
