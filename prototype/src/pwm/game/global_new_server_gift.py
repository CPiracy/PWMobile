"""Sequential gifts for a character signing in to an authored world."""

import sqlite3
from dataclasses import dataclass

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import world_day
from pwm.protocol.global_wire import blob, integer

OPEN_COMMON_LOGIN_REWARDS = 1696
CLAIM = 10031
ASK_INFO = 10948
ASK_STATUS = 11829
SYNC_INFO = 10636
SYNC_STATUS = 12128
VERSION = 1
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_new_server_gifts (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        claimed INTEGER NOT NULL,
        last_day INTEGER NOT NULL
    )
"""


@dataclass(frozen=True)
class NewServerGift:
    """The next claim is determined by saved progress, never by a client-supplied day."""

    rewards: tuple[tuple[tuple[int, int], ...], ...]
    utc_offset_minutes: int

    @classmethod
    def parse(cls, config, bag):
        """Check all bundles against the local item catalog before opening the listener."""
        if not isinstance(config, dict) or config.keys() - {"utc_offset_minutes"} != {"rewards"}:
            raise ValueError("Expected new server gift rewards")
        offset = config.get("utc_offset_minutes", 0)
        if type(offset) is not int or not -720 <= offset <= 840:
            raise ValueError("Invalid new server gift time offset")
        rewards = config["rewards"]
        if not isinstance(rewards, list) or not rewards:
            raise ValueError("Expected at least one new server gift")
        bundles = []
        for reward in rewards:
            if not isinstance(reward, dict) or reward.keys() - {"items", "silver"}:
                raise ValueError("Invalid new server gift")
            items = reward.get("items", [])
            if not isinstance(items, list):
                raise ValueError("Expected a list of new server gift items")
            bundle = {}
            for entry in items:
                if not isinstance(entry, dict) or entry.keys() != {"item_id", "quantity"}:
                    raise ValueError("Expected an item and quantity")
                item, quantity = entry["item_id"], entry["quantity"]
                if (
                    not positive_item_integer(item)
                    or not positive_item_integer(quantity)
                    or bag is None
                    or item not in bag.items
                    or item in bundle
                ):
                    raise ValueError("Invalid or repeated new server gift item")
                bundle[item] = quantity
            if "silver" in reward:
                if not positive_item_integer(reward["silver"]):
                    raise ValueError("Invalid gift silver")
                bundle[SILVER_COIN] = reward["silver"]
            if not bundle:
                raise ValueError("Empty new server gift")
            bundles.append(tuple(bundle.items()))
        return cls(tuple(bundles), offset)

    def day(self, now):
        """Determine the current claim day in the profile's time zone.

        Args:
            now: World clock in seconds.

        Returns:
            Day number at the configured reset.
        """
        return world_day(now, offset_minutes=self.utc_offset_minutes)

    def info(self):
        """Encode the ordered award list for the common login-gift tab."""
        body = bytearray(integer(1, VERSION) + blob(2, b"New Server Gift") + integer(7, len(self.rewards)))
        for index, bundle in enumerate(self.rewards, 1):
            pack = b"".join(integer(1, item) + integer(2, count) + integer(3, 0) for item, count in bundle)
            body.extend(integer(10, index) + blob(11, pack))
        return bytes(body)

    def progress(self, database, role_id, day):
        """Read the count and eligibility for the next unclaimed bundle."""
        row = database.execute(
            """
            SELECT claimed, last_day FROM global_new_server_gifts WHERE character_id = ?
        """,
            (role_id,),
        ).fetchone()
        if row is None:
            return 0, True
        claimed, last_day = row
        return claimed, claimed < len(self.rewards) and last_day < day

    def status(self, database, role_id, day):
        """Encode one role's current login gift state."""
        claimed, ready = self.progress(database, role_id, day)
        return integer(1, VERSION) + integer(2, claimed) + integer(3, ready)

    def claim(self, database, role_id, day, bag, starting_silver):
        """Grant all components and advance the counter within the caller's write transaction."""
        count, eligible = self.progress(database, role_id, day)
        if not eligible:
            return None
        slots, balance = {}, None
        for item, quantity in self.rewards[count]:
            if item == SILVER_COIN:
                balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) + quantity
                if balance > MAX_BALANCE:
                    database.rollback()
                    return None
                save_wallet_balance(database, role_id, SILVER_COIN, balance)
            else:
                changed = add_items(database, role_id, bag, item, quantity, bound=True)
                if changed is None:
                    database.rollback()
                    return None
                slots.update(changed)
        mark = database.execute(
            """
            INSERT INTO global_new_server_gifts (character_id, claimed, last_day) VALUES (?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET claimed = excluded.claimed, last_day = excluded.last_day
        """,
            (role_id, count + 1, day),
        )
        if mark.rowcount != 1:
            raise sqlite3.IntegrityError("Could not save new server gift progress")
        return slots, balance
