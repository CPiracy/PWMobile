"""Configured trait selection for the local game's equipment panel."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_equipment import STARPLATE_SLOT
from pwm.game.global_inventory import MAX_ITEM_INTEGER, consume_item_stack, load_bag, positive_item_integer
from pwm.protocol.global_wire import blob, integer, scalar_fields

STARPLATE_ACTION = 10309
SYNC_STARPLATE = 11980
MOON_STARPLATE = 37799
METAL_STAR = 1
EARTH_TO_METAL_LEVEL = 20
EARTH_TO_METAL_DIVISOR = 10
METAL_ATTACK_PROPERTY = 127
EARTH_ATTACK_PROPERTY = 135
FEED_EXPERIENCE = 0
UPGRADE_STAR = 1
LEVEL_CHANGED = 1
BALANCE_STAR = 6
BALANCE_MATERIAL = 2110
BALANCE_REQUIREMENTS = (1, 2)
FEED_ONE_LEVEL = 4
EXPERIENCE_CHANGED = 2
ACTIVATE_TRAIT = 2
CANCEL_TRAIT = 3
TRAIT_CHANGED = 3
STARPLATE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_starplate_traits (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        star_id INTEGER NOT NULL CHECK (star_id > 0)
    )
"""
STARPLATE_EXPERIENCE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_starplate_experience (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        star_id INTEGER NOT NULL CHECK (star_id > 0),
        experience INTEGER NOT NULL CHECK (experience > 0),
        level INTEGER CHECK (level BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, star_id)
    )
"""
STARPLATE_STARGAZE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_starplate_stargaze_levels (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        star_id INTEGER NOT NULL CHECK (star_id > 0),
        level INTEGER NOT NULL CHECK (level BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, star_id)
    )
"""
STARPLATE_WEEKLY_FEED_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_starplate_weekly_feeds (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        week_start INTEGER NOT NULL,
        used INTEGER NOT NULL CHECK (used > 0)
    )
"""
SECONDS_PER_WEEK = 7 * 86_400
EPOCH_WEEK_START = -3 * 86_400


def week_started_at(now):
    """Return the UTC Monday boundary for a Unix timestamp.

    The Unix epoch was a Thursday, so its week began three days earlier.

    Args:
        now: World clock in Unix seconds.
    Returns:
        The Unix timestamp of Monday at 00:00 UTC.
    """
    return now - (now - EPOCH_WEEK_START) % SECONDS_PER_WEEK


def create_experience_schema(database):
    """Prepare Starplate experience storage and keep earlier experience rows.

    Args:
        database: SQLite connection to the world state.
    """
    database.execute(STARPLATE_EXPERIENCE_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_starplate_experience)")}
    if "level" not in columns:
        database.execute("""
            ALTER TABLE global_starplate_experience ADD COLUMN level INTEGER CHECK (level BETWEEN 1 AND 2147483647)
        """)


def action_fields(payload):
    """Decode the star and operation for the supported zero parameter form.

    Args:
        payload: Encoded Starplate command.
    Returns:
        The requested star and operation, or None for an unsupported form.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) != 3 or values.keys() != {1, 2, 3} or values[3] != 0:
        return None
    return values[1], values[2]


@dataclass(frozen=True)
class ExperienceFeed:
    """Define one material and the experience it can add to a star."""

    star_id: int
    item_id: int
    points: int
    limit: int
    level_up_at: int | None = None
    weekly_limit: int | None = None
    initial_exp: int = 0


@dataclass(frozen=True)
class Starplate:
    """Keep authored stars and their shared activation threshold."""

    item_id: int
    min_star_level: int
    stars: dict[int, int]
    experience_feed: ExperienceFeed | None = None
    balance_upgrade: bool = False

    @classmethod
    def parse(cls, config, bag):
        """Validate an optional profile against the existing equipment rules.

        Args:
            config: JSON profile defining the eligible item and available stars.
            bag: Backpack profile with the corresponding equipment rule.
        Returns:
            The configured profile, or None when disabled.
        Raises:
            ValueError: A star, threshold, or equipment rule is invalid.
        """
        if config is None:
            return None
        required = {"item_id", "min_star_level", "stars"}
        if not isinstance(config, dict) or not required <= config.keys() <= required | {
            "experience_feed",
            "balance_upgrade",
        }:
            raise ValueError("A Starplate profile requires an item, threshold and stars")
        item_id, min_level, stars = (config[key] for key in ("item_id", "min_star_level", "stars"))
        item = bag.equipment.get(item_id) if bag is not None and positive_item_integer(item_id) else None
        if item is None or item.slot != STARPLATE_SLOT or not positive_item_integer(min_level):
            raise ValueError("Starplate requires an eligible item for equipment slot 16 and a positive threshold")
        if (
            not isinstance(stars, dict)
            or not stars
            or any(
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdecimal()
                or len(key) > 10
                or not positive_item_integer(int(key))
                or str(int(key)) != key
                or not positive_item_integer(level)
                for key, level in stars.items()
            )
        ):
            raise ValueError("Starplate needs positive star IDs and levels")
        stars = {int(key): level for key, level in stars.items()}
        feed = config.get("experience_feed")
        if feed is not None:
            required = {"star_id", "item_id", "points", "limit"}
            if (
                not isinstance(feed, dict)
                or not required <= feed.keys() <= required | {"level_up_at", "weekly_limit", "initial_exp"}
                or not all(positive_item_integer(value) for value in feed.values())
                or feed["star_id"] not in stars
                or feed["item_id"] not in bag.items
                or feed["item_id"] == item_id
                or feed["points"] > feed["limit"]
            ):
                raise ValueError("Starplate experience needs one configured star, a material and a positive limit")
            if "level_up_at" in feed and (
                feed["level_up_at"] > feed["limit"] or stars[feed["star_id"]] == MAX_ITEM_INTEGER
            ):
                raise ValueError("Starplate needs a level-up threshold within the experience limit")
            if "initial_exp" in feed and (
                "level_up_at" in feed or feed["initial_exp"] + feed["limit"] > MAX_ITEM_INTEGER
            ):
                raise ValueError("Starplate initial experience requires a fixed level and a valid wire limit")
            feed = ExperienceFeed(**feed)
        balance_upgrade = config.get("balance_upgrade", False)
        if type(balance_upgrade) is not bool or (
            balance_upgrade
            and (
                stars.get(BALANCE_STAR) != 1
                or not all(star in stars for star in BALANCE_REQUIREMENTS)
                or BALANCE_MATERIAL not in bag.items
                or (feed is not None and feed.star_id == BALANCE_STAR)
            )
        ):
            raise ValueError(
                "Balance upgrade requires a level-one Balance, its prerequisite stars and Five-Colored Stone"
            )
        return cls(item_id, min_level, stars, feed, balance_upgrade)

    def equipped(self, database, role_id):
        """Return whether the selected role is wearing the configured item."""
        return (
            database.execute(
                """
            SELECT 1 FROM global_equipment WHERE character_id = ? AND slot = ? AND item_id = ?
        """,
                (role_id, STARPLATE_SLOT, self.item_id),
            ).fetchone()
            is not None
        )

    def selected(self, database, role_id):
        """Return the eligible saved selection or zero for an inactive trait."""
        result = database.execute(
            "SELECT star_id FROM global_starplate_traits WHERE character_id = ?", (role_id,)
        ).fetchone()
        return result[0] if result and self.star_level(database, role_id, result[0]) >= self.min_star_level else 0

    def star_level(self, database, role_id, star):
        """Return the configured or earned level of a star in this profile.

        Args:
            database: SQLite connection for the selected character's state.
            role_id: ID of the selected character.
            star: Star whose eligibility is being evaluated.
        Returns:
            The effective level, or zero when the star is absent from the profile.
        """
        if star not in self.stars:
            return 0
        row = database.execute(
            """
            SELECT level FROM global_starplate_experience WHERE character_id = ? AND star_id = ?
        """,
            (role_id, star),
        ).fetchone()
        return max(self.stars[star], row[0] or 0) if row is not None else self.stars[star]

    def change_selection(self, database, role_id, star, operation):
        """Commit a valid activation or cancellation in the caller's transaction.

        An activation replaces only this character's active trait. A stale
        cancellation cannot clear the trait selected by a later command.

        Args:
            database: SQLite connection in the caller's write transaction.
            role_id: ID of the authenticated and selected character.
            star: Star requested by the role.
            operation: Activation or cancellation operation.
        Returns:
            The active star ID, zero after cancellation, or None on rejection.
        """
        if (
            operation not in (ACTIVATE_TRAIT, CANCEL_TRAIT)
            or not self.equipped(database, role_id)
            or self.star_level(database, role_id, star) < self.min_star_level
        ):
            return None
        active = self.selected(database, role_id)
        if operation == CANCEL_TRAIT:
            if active != star:
                return None
            removed = database.execute("DELETE FROM global_starplate_traits WHERE character_id = ?", (role_id,))
            return 0 if removed.rowcount == 1 else None
        if active == star:
            return active
        saved = database.execute(
            """
            INSERT INTO global_starplate_traits (character_id, star_id) VALUES (?, ?)
            ON CONFLICT (character_id) DO UPDATE SET star_id = excluded.star_id
        """,
            (role_id, star),
        )
        return star if saved.rowcount == 1 else None

    def balance_level(self, database, role_id):
        """Read the saved Balance rank, falling back to the profile's starting level.

        Args:
            database: Connection holding the current Starplate state.
            role_id: Owner of the equipped Starplate.

        Returns:
            The current Balance rank.
        """
        row = database.execute(
            """
            SELECT level FROM global_starplate_stargaze_levels WHERE character_id = ? AND star_id = ?
        """,
            (role_id, BALANCE_STAR),
        ).fetchone()
        return row[0] if row is not None else self.stars[BALANCE_STAR]

    def upgrade_balance(self, database, role_id, star):
        """Spend one Five-Colored Stone and save the next Balance rank.

        The caller owns the write transaction, so the material is restored if
        the rank cannot be stored.

        Args:
            database: Connection holding the caller's write transaction.
            role_id: Owner of the equipped Starplate.
            star: Star requested by the client.

        Returns:
            Changed Bag slots, or None if the upgrade is unavailable.

        Raises:
            IntegrityError: A checked write could not be saved.
        """
        if (
            not self.balance_upgrade
            or star != BALANCE_STAR
            or not self.equipped(database, role_id)
            or self.balance_level(database, role_id) != 1
            or any(self.star_level(database, role_id, required) < 2 for required in BALANCE_REQUIREMENTS)
        ):
            return None
        material = next(
            ((slot, stack) for slot, stack in load_bag(database, role_id).items() if stack.item_id == BALANCE_MATERIAL),
            None,
        )
        if material is None:
            return None
        slot, stack = material
        slots = consume_item_stack(database, role_id, slot, stack, 1)
        saved = database.execute(
            """
            INSERT INTO global_starplate_stargaze_levels (character_id, star_id, level) VALUES (?, ?, ?)
        """,
            (role_id, star, 2),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Starplate Balance rank")
        return slots

    def add_experience(self, database, role_id, star, *, now, gain_level=False):
        """Spend one authored material and persist experience and quota together.

        Args:
            database: SQLite connection in the caller's write transaction.
            role_id: ID of the authenticated and selected character.
            star: Star receiving experience.
            now: World clock in Unix seconds.
            gain_level: Whether the command requires fulfilling the optional level threshold.

        Returns:
            The changed backpack slots, or None when the request is denied.

        Raises:
            IntegrityError: A validated item, experience, or quota write was not stored.
        """
        feed = self.experience_feed
        if feed is None or feed.star_id != star or not self.equipped(database, role_id):
            return None
        week_start = week_started_at(now)
        if feed.weekly_limit is not None and self.weekly_feeds_used(database, role_id, week_start) >= feed.weekly_limit:
            return None
        row = database.execute(
            """
            SELECT experience, level FROM global_starplate_experience WHERE character_id = ? AND star_id = ?
        """,
            (role_id, star),
        ).fetchone()
        previous, level = row if row is not None else (0, None)
        experience = previous + feed.points
        if experience > feed.limit:
            return None
        if gain_level:
            if level is not None or feed.level_up_at is None or experience < feed.level_up_at:
                return None
            level = self.stars[star] + 1
        material = next(
            ((slot, stack) for slot, stack in load_bag(database, role_id).items() if stack.item_id == feed.item_id),
            None,
        )
        if material is None:
            return None
        slot, stack = material
        slots = consume_item_stack(database, role_id, slot, stack, 1)
        saved = database.execute(
            """
            INSERT INTO global_starplate_experience (character_id, star_id, experience, level) VALUES (?, ?, ?, ?)
            ON CONFLICT (character_id, star_id) DO UPDATE SET experience = excluded.experience, level = excluded.level
        """,
            (role_id, star, experience, level),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Starplate experience")
        if feed.weekly_limit is not None:
            saved_quota = database.execute(
                """
                INSERT INTO global_starplate_weekly_feeds (character_id, week_start, used) VALUES (?, ?, 1)
                ON CONFLICT (character_id) DO UPDATE SET
                    week_start = excluded.week_start,
                    used = CASE WHEN global_starplate_weekly_feeds.week_start = excluded.week_start
                                THEN global_starplate_weekly_feeds.used + 1 ELSE 1 END
            """,
                (role_id, week_start),
            )
            if saved_quota.rowcount != 1:
                raise IntegrityError("Could not save Starplate weekly feed quota")
        return slots

    def weekly_feeds_used(self, database, role_id, week_start):
        """Read the recorded usage for the current quota period.

        Args:
            database: SQLite connection for the selected character's state.
            role_id: ID of the authenticated and selected character.
            week_start: UTC Monday boundary in Unix seconds.
        Returns:
            The number of successful feeds this week or zero for an earlier window.
        """
        row = database.execute(
            """
            SELECT used FROM global_starplate_weekly_feeds WHERE character_id = ? AND week_start = ?
        """,
            (role_id, week_start),
        ).fetchone()
        return row[0] if row is not None else 0

    def packet(self, database, role_id, profession, *, now, sync_type=0):
        """Serialize the current stars, selection, and weekly usage for their owner.

        Args:
            database: SQLite connection for the selected character's state.
            role_id: ID of the authenticated and selected character.
            profession: Class of the role receiving the snapshot.
            now: World clock in Unix seconds.
            sync_type: Initial snapshot, a trait selection update or an experience update.
        Returns:
            The encoded Starplate snapshot.
        """
        opened = self.equipped(database, role_id)
        stars = []
        active = 0
        feed = self.experience_feed
        if opened:
            active = self.selected(database, role_id)
            progress = {
                star: (points, level)
                for star, points, level in database.execute(
                    """
                SELECT star_id, experience, level FROM global_starplate_experience WHERE character_id = ?
            """,
                    (role_id,),
                )
            }
            for star, initial in sorted(self.stars.items()):
                points, level = progress.get(star, (0, None))
                current = max(initial, level or 0)
                if self.balance_upgrade and star == BALANCE_STAR:
                    current, points = self.balance_level(database, role_id), 0
                elif feed is not None and feed.star_id == star and current == initial:
                    points = min(MAX_ITEM_INTEGER, points + feed.initial_exp)
                stars.append(blob(1, integer(1, star) + integer(2, current) + integer(3, points) + integer(4, 0)))
        used = (
            0
            if feed is None or feed.weekly_limit is None
            else self.weekly_feeds_used(database, role_id, week_started_at(now))
        )
        return (
            b"".join(stars)
            + integer(2, int(opened))
            + integer(3, used)
            + integer(4, active)
            + integer(5, sync_type)
            + integer(6, profession)
            + integer(7, 0)
        )
