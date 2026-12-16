"""Authored Daily Sign-In calendars for the Global lab."""

import sqlite3
from dataclasses import dataclass

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import DAY_SECONDS, world_day
from pwm.protocol.global_wire import integer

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
        claimed_on_day INTEGER CHECK (claimed_on_day >= day),
        PRIMARY KEY (character_id, starts_at, day)
    )
"""


@dataclass(frozen=True)
class DailySignInReward:
    item_id: int = 0
    quantity: int = 0
    silver: int = 0


@dataclass(frozen=True)
class LateSignIn:
    activity_points: int
    limit: int


@dataclass(frozen=True)
class DailySignIn:
    starts_at: int | None
    rewards: tuple[DailySignInReward, ...]
    late_sign_in: LateSignIn | None = None
    reset_with_world: bool = False

    def create_schema(self, database):
        """Initialize claims and preserve calendar marks created before Late Sign-in.

        Args:
            database: SQLite connection in the caller's schema transaction.
        """
        if self.starts_at is None:
            database.execute(DAILY_SIGN_IN_SCHEMA)
            return
        database.execute(CALENDAR_SCHEMA)
        columns = {row[1] for row in database.execute("PRAGMA table_info(global_daily_sign_in_claims)")}
        if "claimed_on_day" not in columns:
            database.execute("""
                ALTER TABLE global_daily_sign_in_claims ADD COLUMN claimed_on_day INTEGER CHECK (claimed_on_day >= day)
            """)

    def day(self, now):
        """Find the active day in the authored calendar.

        Args:
            now: Current time in Unix seconds.

        Returns:
            A one-based day, zero before opening, or the length plus one after closing.
        """
        if self.starts_at is None:
            return FIRST_DAY
        if now < self.starts_at:
            return 0
        if self.reset_with_world:
            elapsed = world_day(now) - world_day(self.starts_at)
        else:
            elapsed = int((now - self.starts_at) // DAY_SECONDS)
        return min(elapsed, len(self.rewards)) + 1

    def claims(self, database, role_id):
        """Read the recorded claim days for a role in this calendar.

        Args:
            database: SQLite connection.
            role_id: ID of the character whose calendar is being read.

        Returns:
            A mapping from each awarded day to the calendar day on which it was claimed.
        """
        if self.starts_at is None:
            rows = database.execute("SELECT 1, 1 FROM global_first_daily_sign_in WHERE character_id = ?", (role_id,))
        else:
            rows = database.execute(
                """
                SELECT day, COALESCE(claimed_on_day, day) FROM global_daily_sign_in_claims
                WHERE character_id = ? AND starts_at = ?
            """,
                (role_id, self.starts_at),
            )
        return dict(rows)

    def can_claim(self, day, selected, claims, activity_points):
        """Check whether a calendar claim is available for the selected reward.

        Args:
            day: Current day, including the values before opening and after closing.
            selected: One-based day of the selected reward.
            claims: Awarded days mapped to their actual claim days.
            activity_points: Activity earned today in the configured Activeness profile.

        Returns:
            Whether the selected reward can be granted once.
        """
        if not FIRST_DAY <= day <= len(self.rewards) or selected in claims:
            return False
        if selected == day:
            return True
        late = self.late_sign_in
        if late is None or day not in claims or activity_points < late.activity_points:
            return False
        late_days = {claimed_on for reward_day, claimed_on in claims.items() if reward_day < claimed_on}
        first_missed = next((index for index in range(FIRST_DAY, day) if index not in claims), None)
        return selected == first_missed and day not in late_days and len(late_days) < late.limit

    def packet(self, day, claims):
        """Encode a calendar snapshot with parallel lists of day and item fields.

        Args:
            day: Current day, including the values before opening and after closing.
            claims: Awarded days mapped to their actual claim days.

        Returns:
            The protobuf payload of the Daily Sign-In snapshot.
        """
        late = self.late_sign_in
        fields = []
        for index, reward in enumerate(self.rewards, FIRST_DAY):
            fields.extend(
                (
                    (2, index),
                    (3, SIGNED if index in claims else NOT_SIGNED),
                    (5, 0),
                    (6, 0),
                    (7, reward.silver),
                    (9, 0),
                    (10, reward.item_id),
                    (11, reward.quantity),
                    (12, 0),
                    (13, 0),
                    (14, late.activity_points if late else 100),
                )
            )
        display_day = min(max(day, FIRST_DAY), len(self.rewards))
        late_days = {claimed_on for reward_day, claimed_on in claims.items() if reward_day < claimed_on}
        selected = display_day
        if late and day == display_day and day in claims and day not in late_days and len(late_days) < late.limit:
            selected = next((index for index in range(FIRST_DAY, day) if index not in claims), display_day)
        fields.extend(
            (
                (15, display_day),
                (16, 1),
                (17, selected),
                (18, len(claims)),
                (19, int(day in claims)),
                (20, len(late_days)),
                (21, int(day in late_days)),
                (22, 1),
                (23, int(day == display_day)),
                (24, late.limit if late else 0),
            )
        )
        return b"".join(integer(tag, value) for tag, value in fields)

    def grant(self, database, role_id, bag, day, *, claimed_on, starting_silver):
        """Grant the day's item or silver and write its mark in the same transaction.

        Args:
            database: SQLite connection in the caller's write transaction.
            role_id: ID of the character eligible to claim.
            bag: Backpack profile for the character.
            day: Unclaimed reward day confirmed by the caller.
            claimed_on: Active calendar day on which the reward is granted.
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
            mark = database.execute(
                """
                INSERT INTO global_daily_sign_in_claims (character_id, starts_at, day, claimed_on_day)
                VALUES (?, ?, ?, ?)
            """,
                (role_id, self.starts_at, day, claimed_on),
            )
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
    if (
        not isinstance(config, dict)
        or not {"starts_at", "rewards"} <= config.keys()
        or config.keys() - {"starts_at", "rewards", "late_sign_in", "reset_with_world"}
    ):
        raise ValueError("A daily sign-in calendar requires an explicit start and rewards")
    reset_with_world = config.get("reset_with_world", False)
    if type(reset_with_world) is not bool:
        raise ValueError("reset_with_world must be a boolean")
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
    late_sign_in = None
    if "late_sign_in" in config:
        settings = config["late_sign_in"]
        if (
            not isinstance(settings, dict)
            or settings.keys() != {"activity_points", "limit"}
            or not all(positive_item_integer(value) for value in settings.values())
        ):
            raise ValueError("Invalid Late Sign-in thresholds")
        late_sign_in = LateSignIn(**settings)
    return DailySignIn(start, tuple(entries), late_sign_in, reset_with_world)
