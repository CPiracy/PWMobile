"""First-rank Constellation upgrades for an authored Global profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import consume_item_stack, load_bag, positive_item_integer
from global_star_shift import StarShift
from global_wire import blob, integer, scalar_fields


UPGRADE_SLOT = 12411
UPGRADE_RESULT = 10444
PLANET_INFO = 11138
PLANET_UNLOCKED = 1
SLOT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_constellation_slots (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        planet_id INTEGER NOT NULL,
        slot_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, planet_id, slot_id)
    )
"""


@dataclass(frozen=True)
class Slot:
    """Define one material price and the preceding slot in the profile."""

    item_id: int
    quantity: int
    previous_slot: int | None


@dataclass(frozen=True)
class Constellation:
    """An unlocked planet with a configured sequence of first-rank upgrades."""

    planet_id: int
    minimum_level: int
    slots: dict[int, Slot]
    star_shift: StarShift | None

    @classmethod
    def parse(cls, config, bag):
        """Parse the optional authored Constellation profile.

        Args:
            config: Planet ID, minimum role level, ordered slots and optional Star Shift.
            bag: Backpack profile with the required materials.
        Returns:
            A configured Constellation or None when disabled.
        Raises:
            ValueError: A definition is invalid or references an unavailable item.
        """
        if config is None:
            return None
        if (bag is None or not isinstance(config, dict)
                or config.keys() - {"star_shift"} != {"planet_id", "minimum_level", "slots"}
                or not all(positive_item_integer(config[field]) for field in ("planet_id", "minimum_level"))
                or not isinstance(config["slots"], list) or not config["slots"]):
            raise ValueError("Constellation requires a backpack, a planet, a minimum level and an ordered slot list")
        slots = {}
        previous_slot = None
        for row in config["slots"]:
            if (not isinstance(row, dict) or row.keys() != {"slot_id", "item_id", "quantity"}
                    or not all(map(positive_item_integer, row.values()))
                    or row["item_id"] not in bag.items or row["slot_id"] in slots):
                raise ValueError("Constellation slots need distinct IDs and quantities of configured Bag items")
            slots[row["slot_id"]] = Slot(row["item_id"], row["quantity"], previous_slot)
            previous_slot = row["slot_id"]
        return cls(config["planet_id"], config["minimum_level"], slots, StarShift.parse(config.get("star_shift"), slots))

    def upgraded_slots(self, database, role_id):
        """Read the selected role's completed first ranks for this planet.

        Args:
            database: Connection to the character database.
            role_id: Current role whose account ownership has been checked.
        Returns:
            The set of completed slot IDs.
        """
        return {slot_id for slot_id, in database.execute("""
            SELECT slot_id FROM global_constellation_slots WHERE character_id = ? AND planet_id = ?
        """, (role_id, self.planet_id))}

    def unlocked(self, level, slot_id, upgraded):
        """Check the minimum role level and preceding slot's first rank.

        Args:
            level: Current character level.
            slot_id: Profile slot whose access is being checked.
            upgraded: Set of committed first-rank slots.
        Returns:
            Whether the slot is available for a new operation.
        """
        previous = self.slots[slot_id].previous_slot
        return level >= self.minimum_level and (previous is None or previous in upgraded)

    def snapshot(self, database, role, upgraded):
        """Encode the planet and its ordered slot IDs, ranks and unlock flags.

        Args:
            database: Connection containing the role's confirmed replacement properties.
            role: Authenticated character whose state is being encoded.
            upgraded: Set of committed first-rank slots.
        Returns:
            Encoded planet-state payload.
        """
        fields = integer(1, self.planet_id) + integer(2, PLANET_UNLOCKED)
        for slot_id in self.slots:
            rank = int(slot_id in upgraded)
            unlocked = rank or self.unlocked(role["level"], slot_id, upgraded)
            slot = integer(1, slot_id) + integer(2, rank) + integer(3, int(unlocked))
            if unlocked and self.star_shift is not None and slot_id == self.star_shift.slot_id:
                slot += self.star_shift.current(database, role["id"], self.planet_id).slot_fields()
            fields += blob(3, slot)
        return blob(1, fields)

    def upgrade(self, database, role, slot_id):
        """Commit the configured first-rank purchase with its Bag cost.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            slot_id: Configured slot requested by the client.
        Returns:
            Changed Bag slots and the new state payload, or None for a refusal.
        Raises:
            IntegrityError: A rank or material write failed and needs rollback.
        """
        role_id = role["id"]
        slot = self.slots[slot_id]
        upgraded = self.upgraded_slots(database, role_id)
        if slot_id in upgraded or not self.unlocked(role["level"], slot_id, upgraded):
            return None
        materials = [(index, stack) for index, stack in load_bag(database, role_id).items()
                     if stack.item_id == slot.item_id]
        if sum(stack.quantity for _, stack in materials) < slot.quantity:
            return None

        changes = {}
        remaining = slot.quantity
        for index, stack in materials:
            amount = min(remaining, stack.quantity)
            changes.update(consume_item_stack(database, role_id, index, stack, amount))
            remaining -= amount
            if not remaining:
                break
        saved = database.execute("""
            INSERT INTO global_constellation_slots (character_id, planet_id, slot_id) VALUES (?, ?, ?)
        """, (role_id, self.planet_id, slot_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the validated Constellation upgrade")
        return changes, self.snapshot(database, role, upgraded | {slot_id})


def upgrade_request(payload):
    """Read one normal upgrade with an explicit zero blessing mode.

    Args:
        payload: Protobuf bytes without framing or transport encoding.
    Returns:
        The requested slot ID, or None for malformed or unsupported requests.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    slot_id = values.get(1)
    if len(fields) == 2 and values.get(2) == 0 and positive_item_integer(slot_id):
        return slot_id
    return None
