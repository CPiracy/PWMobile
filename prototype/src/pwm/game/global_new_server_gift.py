"""Sequential gifts for a character signing in to an authored world."""

from dataclasses import dataclass

from pwm.db import gifts
from pwm.db.gifts import SCHEMA as SCHEMA
from pwm.db.transaction import savepoint
from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.global_world_time import world_day
from pwm.protocol.catalog import command_type

OPEN_COMMON_LOGIN_REWARDS = 1696
CLAIM = 10031
ASK_INFO = 10948
ASK_STATUS = 11829
SYNC_INFO = 10636
SYNC_STATUS = 12128
VERSION = 1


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
        packet = command_type(SYNC_INFO)(f1=VERSION, f2="New Server Gift", f7=len(self.rewards))
        for index, bundle in enumerate(self.rewards, 1):
            packet.f10.append(index)
            pack = packet.f11.add()
            for item, count in bundle:
                pack.f1.append(item)
                pack.f2.append(count)
                pack.f3.append(0)
        return packet.SerializeToString()

    def progress(self, database, role_id, day):
        """Read the count and eligibility for the next unclaimed bundle."""
        row = gifts.progress(database, role_id)
        if row is None:
            return 0, True
        claimed, last_day = row
        return claimed, claimed < len(self.rewards) and last_day < day

    def status(self, database, role_id, day):
        """Encode one role's current login gift state."""
        claimed, ready = self.progress(database, role_id, day)
        return command_type(SYNC_STATUS)(f1=[VERSION], f2=[claimed], f3=[int(ready)]).SerializeToString()

    def claim(self, database, role_id, day, bag, starting_silver, *, deliver=add_items):
        """Grant all components and advance the counter within the caller's write transaction."""
        count, eligible = self.progress(database, role_id, day)
        if not eligible:
            return None
        with savepoint(database) as rollback:
            slots, balance = {}, None
            for item, quantity in self.rewards[count]:
                if item == SILVER_COIN:
                    balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) + quantity
                    if balance > MAX_BALANCE:
                        rollback()
                        return None
                    save_wallet_balance(database, role_id, SILVER_COIN, balance)
                else:
                    changed = deliver(database, role_id, bag, item, quantity, bound=True)
                    if changed is None:
                        rollback()
                        return None
                    slots.update(changed)
            gifts.mark_claimed(database, role_id, count + 1, day)
            return slots, balance
