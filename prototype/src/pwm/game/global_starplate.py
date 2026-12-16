"""Configured trait selection for the local game's equipment panel."""

from dataclasses import dataclass

from pwm.db import stars as store
from pwm.db.stars import STARPLATE_EXPERIENCE_SCHEMA as STARPLATE_EXPERIENCE_SCHEMA
from pwm.db.stars import STARPLATE_SCHEMA as STARPLATE_SCHEMA
from pwm.db.stars import STARPLATE_STARGAZE_SCHEMA as STARPLATE_STARGAZE_SCHEMA
from pwm.db.stars import STARPLATE_WEEKLY_FEED_SCHEMA as STARPLATE_WEEKLY_FEED_SCHEMA
from pwm.db.stars import create_experience_schema as create_experience_schema
from pwm.game.global_equipment import STARPLATE_SLOT
from pwm.game.global_inventory import MAX_ITEM_INTEGER, consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_world_time import world_week_start as week_started_at
from pwm.protocol.catalog import command_type, single_values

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


def action_fields(payload, *, decoded=None):
    """Decode the star and operation for the supported zero parameter form.

    Args:
        payload: Encoded Starplate command.
        decoded: Optional request model from the dispatcher.
    Returns:
        The requested star and operation, or None for an unsupported form.
    """
    values = single_values(STARPLATE_ACTION, payload, decoded=decoded)
    if not values or values.keys() != {1, 2, 3} or values[3] != 0:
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
        return store.equipped(database, role_id, STARPLATE_SLOT, self.item_id)

    def selected(self, database, role_id):
        """Return the eligible saved selection or zero for an inactive trait."""
        selected = store.selected(database, role_id)
        return selected if selected and self.star_level(database, role_id, selected) >= self.min_star_level else 0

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
        row = store.experience(database, role_id, star)
        return max(self.stars[star], row[1] or 0) if row is not None else self.stars[star]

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
            return store.select_trait(database, role_id, 0)
        if active == star:
            return active
        return store.select_trait(database, role_id, star)

    def balance_level(self, database, role_id):
        """Read the saved Balance rank, falling back to the profile's starting level.

        Args:
            database: Connection holding the current Starplate state.
            role_id: Owner of the equipped Starplate.

        Returns:
            The current Balance rank.
        """
        return store.balance_level(database, role_id, BALANCE_STAR) or self.stars[BALANCE_STAR]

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
        store.save_balance(database, role_id, star, 2)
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
        row = store.experience(database, role_id, star)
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
        store.save_feed(
            database, role_id, star, experience, level, week_start=week_start if feed.weekly_limit is not None else None
        )
        return slots

    def weekly_feeds_used(self, database, role_id, week_start):
        """Read the recorded usage for the current quota period.

        Args:
            database: SQLite connection for the selected character's state.
            role_id: ID of the authenticated and selected character.
            week_start: Weekly reset boundary in Unix seconds.
        Returns:
            The number of successful feeds this week or zero for an earlier window.
        """
        return store.feed_count(database, role_id, week_start)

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
        update = command_type(SYNC_STARPLATE)(f2=int(opened), f5=sync_type, f6=profession, f7=0)
        active = 0
        feed = self.experience_feed
        if opened:
            active = self.selected(database, role_id)
            progress = store.progress(database, role_id)
            for star, initial in sorted(self.stars.items()):
                points, level = progress.get(star, (0, None))
                current = max(initial, level or 0)
                if self.balance_upgrade and star == BALANCE_STAR:
                    current, points = self.balance_level(database, role_id), 0
                elif feed is not None and feed.star_id == star and current == initial:
                    points = min(MAX_ITEM_INTEGER, points + feed.initial_exp)
                update.f1.add(f1=star, f2=current, f3=points, f4=0)
        used = (
            0
            if feed is None or feed.weekly_limit is None
            else self.weekly_feeds_used(database, role_id, week_started_at(now))
        )
        update.f3 = used
        update.f4 = active
        return update.SerializeToString()
