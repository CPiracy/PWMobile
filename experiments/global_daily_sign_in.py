"""Authored Daily Sign-In calendars for the Global lab."""

from dataclasses import dataclass
import sqlite3

from global_inventory import add_items, positive_item_integer
from global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from global_wire import integer


OPEN_DAILY_SIGN_IN = 49
CLAIM_DAILY_SIGN_IN = 11934
SYNC_DAILY_SIGN_IN = 11823
FIRST_REWARD = 807
FIRST_DAY = 1
NOT_SIGNED = 1
SIGNED = 2
DAILY_SIGN_IN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_first_daily_sign_in (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE
    )
"""
CALENDAR_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_daily_sign_in_claims (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        starts_at INTEGER NOT NULL,
        day INTEGER NOT NULL,
        PRIMARY KEY (character_id, starts_at, day)
    )
"""


@dataclass(frozen=True)
class DailySignInReward:
    item_id: int = 0
    quantity: int = 0
    silver: int = 0


@dataclass(frozen=True)
class DailySignIn:
    starts_at: int | None
    rewards: tuple[DailySignInReward, ...]

    def day(self, now):
        """Find the active day in the authored calendar.

        Args:
            now: Current time in Unix seconds.

        Returns:
            A one-based day, zero before opening, or the length plus one after closing.
        """
        if self.starts_at is None:
            return FIRST_DAY
        day = int((now - self.starts_at) // 86400) + 1
        return min(max(day, 0), len(self.rewards) + 1)

    def claims(self, database, role_id):
        """Read the recorded claim days for a role in this calendar.

        Args:
            database: SQLite connection.
            role_id: ID of the character whose calendar is being read.

        Returns:
            A set of one-based days with a recorded grant.
        """
        if self.starts_at is None:
            rows = database.execute("SELECT 1 FROM global_first_daily_sign_in WHERE character_id = ?", (role_id,))
        else:
            rows = database.execute("""
                SELECT day FROM global_daily_sign_in_claims WHERE character_id = ? AND starts_at = ?
            """, (role_id, self.starts_at))
        return {day for day, in rows}

    def packet(self, day, claims):
        """Encode a calendar snapshot with parallel lists of day and item fields.

        Args:
            day: Current day, including the values before opening and after closing.
            claims: Days already claimed in this calendar by the selected character.

        Returns:
            The protobuf payload of the Daily Sign-In snapshot.
        """
        fields = []
        for index, reward in enumerate(self.rewards, FIRST_DAY):
            fields.extend(((2, index), (3, SIGNED if index in claims else NOT_SIGNED),
                           (5, 0), (6, 0), (7, reward.silver), (9, 0),
                           (10, reward.item_id), (11, reward.quantity),
                           (12, 0), (13, 0), (14, 100)))
        display_day = min(max(day, FIRST_DAY), len(self.rewards))
        fields.extend(((15, display_day), (16, 1), (17, display_day), (18, len(claims)), (19, int(day in claims)),
                       (20, 0), (21, 0), (22, 1), (23, int(day == display_day)), (24, 0)))
        return b"".join(integer(tag, value) for tag, value in fields)

    def grant(self, database, role_id, bag, day, *, starting_silver):
        """Grant the day's item or silver and write its mark in the same transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role_id: ID of the character eligible to claim.
            bag: Backpack profile for the character.
            day: Active, unclaimed day confirmed by the caller.
            starting_silver: Initial silver balance for characters without a wallet row.

        Returns:
            Updated bag slots and an optional silver balance, or None if the reward cannot fit.

        Raises:
            sqlite3.IntegrityError: The claim mark was not inserted.
        """
        reward = self.rewards[day - FIRST_DAY]
        slots, balance = (), None
        if reward.silver:
            balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) + reward.silver
            if balance > MAX_BALANCE:
                return None
            save_wallet_balance(database, role_id, SILVER_COIN, balance)
        else:
            slots = add_items(database, role_id, bag, reward.item_id, reward.quantity, bound=True)
            if slots is None:
                return None
        if self.starts_at is None:
            mark = database.execute("INSERT INTO global_first_daily_sign_in (character_id) VALUES (?)", (role_id,))
        else:
            mark = database.execute("""
                INSERT INTO global_daily_sign_in_claims (character_id, starts_at, day) VALUES (?, ?, ?)
            """, (role_id, self.starts_at, day))
        if mark.rowcount != 1:
            raise sqlite3.IntegrityError("Daily sign-in claim marker was not inserted")
        return slots, balance


def parse_daily_sign_in(config, bag):
    """Load an authored calendar or retain the existing fixed first-day profile.

    Args:
        config: False to disable, True for the fixed first day, or a calendar mapping.
        bag: Backpack profile that defines the reward items it can accept.

    Returns:
        The Daily Sign-In profile, or None when disabled.

    Raises:
        ValueError: The calendar or one of its reward entries is invalid.
    """
    if config is False:
        return None
    if config is True:
        if bag is None or FIRST_REWARD not in bag.items:
            raise ValueError("Daily sign-in requires item 807 in the authored Bag")
        return DailySignIn(None, (DailySignInReward(item_id=FIRST_REWARD, quantity=1),))
    if not isinstance(config, dict) or config.keys() != {"starts_at", "rewards"}:
        raise ValueError("A daily sign-in calendar requires an explicit start and rewards")
    start, rewards = config["starts_at"], config["rewards"]
    if type(start) is not int or not 0 <= start < 2**53 or not isinstance(rewards, list) or not 1 <= len(rewards) <= 28:
        raise ValueError("Invalid daily sign-in start or calendar length")
    entries = []
    for reward in rewards:
        if not isinstance(reward, dict) or not all(positive_item_integer(value) for value in reward.values()):
            raise ValueError("Invalid daily sign-in calendar reward")
        if reward.keys() == {"silver"}:
            entries.append(DailySignInReward(silver=reward["silver"]))
        elif reward.keys() == {"item_id", "quantity"} and bag is not None and reward["item_id"] in bag.items:
            entries.append(DailySignInReward(item_id=reward["item_id"], quantity=reward["quantity"]))
        else:
            raise ValueError("Invalid daily sign-in calendar reward")
    return DailySignIn(start, tuple(entries))
