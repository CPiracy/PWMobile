"""Constellation slot upgrades for an authored Global profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import positive_item_integer, spend_material
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.global_star_shift import StarShift
from pwm.protocol.catalog import command_type, unsigned_arguments

UPGRADE_SLOT = 12411
UPGRADE_RESULT = 10444
PLANET_INFO = 11138
PLANET_UNLOCKED = 1
SLOT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_constellation_slots (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        planet_id INTEGER NOT NULL,
        slot_id INTEGER NOT NULL,
        rank INTEGER NOT NULL DEFAULT 1 CHECK (rank > 0),
        PRIMARY KEY (character_id, planet_id, slot_id)
    )
"""


def initialize_slots(database):
    """Create the rank table or migrate committed first ranks in place.

    Args:
        database: Connection in the server's schema initialization transaction.
    """
    database.execute(SLOT_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_constellation_slots)")}
    if "rank" not in columns:
        database.execute(
            "ALTER TABLE global_constellation_slots ADD COLUMN rank INTEGER NOT NULL DEFAULT 1 CHECK (rank > 0)"
        )


@dataclass(frozen=True)
class Slot:
    """Define a per-rank material price, rank cap and preceding slot requirement."""

    item_id: int
    quantity: int
    previous_slot: int | None
    max_rank: int = 1
    previous_min_rank: int = 1
    silver_cost: int = 0


@dataclass(frozen=True)
class Constellation:
    """An unlocked planet with an ordered sequence of upgradable slots."""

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
        if (
            bag is None
            or not isinstance(config, dict)
            or config.keys() - {"star_shift"} != {"planet_id", "minimum_level", "slots"}
            or not all(positive_item_integer(config[field]) for field in ("planet_id", "minimum_level"))
            or not isinstance(config["slots"], list)
            or not config["slots"]
        ):
            raise ValueError("Constellation requires a backpack, a planet, a minimum level and an ordered slot list")
        slots = {}
        previous_slot = None
        for row in config["slots"]:
            if (
                not isinstance(row, dict)
                or row.keys() - {"max_rank", "previous_min_rank", "silver_cost"} != {"slot_id", "item_id", "quantity"}
                or not all(positive_item_integer(value) for key, value in row.items() if key != "silver_cost")
                or row["item_id"] not in bag.items
                or row["slot_id"] in slots
            ):
                raise ValueError("Constellation slots need distinct IDs and quantities of configured Bag items")
            maximum = row.get("max_rank", 1)
            if maximum not in (1, 2) or (previous_slot is None and "previous_min_rank" in row):
                raise ValueError("Constellation supports ranks 1 and 2, and a prerequisite only after the first slot")
            silver_cost = row.get("silver_cost", 0)
            if type(silver_cost) is not int or not 0 <= silver_cost <= MAX_BALANCE:
                raise ValueError("Constellation silver cost must be a nonnegative wallet amount")
            slots[row["slot_id"]] = Slot(
                row["item_id"], row["quantity"], previous_slot, maximum, row.get("previous_min_rank", 1), silver_cost
            )
            previous_slot = row["slot_id"]
        return cls(
            config["planet_id"], config["minimum_level"], slots, StarShift.parse(config.get("star_shift"), slots, bag)
        )

    def slot_ranks(self, database, role_id):
        """Read the selected role's committed ranks for this planet.

        Args:
            database: Connection to the character database.
            role_id: Current role whose account ownership has been checked.
        Returns:
            A mapping from upgraded slot IDs to their stored ranks.
        """
        return dict(
            database.execute(
                """
            SELECT slot_id, rank FROM global_constellation_slots WHERE character_id = ? AND planet_id = ?
        """,
                (role_id, self.planet_id),
            )
        )

    def unlocked(self, level, slot_id, ranks):
        """Check the minimum role level and the preceding slot's required rank.

        Args:
            level: Current character level.
            slot_id: Profile slot whose access is being checked.
            ranks: Committed ranks by slot ID.
        Returns:
            Whether the slot is available for a new operation.
        """
        slot = self.slots[slot_id]
        return level >= self.minimum_level and (
            slot.previous_slot is None or ranks.get(slot.previous_slot, 0) >= slot.previous_min_rank
        )

    def snapshot(self, database, role, ranks):
        """Encode the planet and its ordered slot IDs, ranks and unlock flags.

        Args:
            database: Connection containing the role's confirmed replacement properties.
            role: Authenticated character whose state is being encoded.
            ranks: Committed ranks by slot ID.
        Returns:
            Encoded planet-state payload.
        """
        snapshot = command_type(PLANET_INFO)()
        planet = snapshot.f1.add(f1=self.planet_id, f2=PLANET_UNLOCKED)
        for slot_id in self.slots:
            rank = ranks.get(slot_id, 0)
            unlocked = bool(rank) or self.unlocked(role["level"], slot_id, ranks)
            slot = planet.f3.add(f1=slot_id, f2=rank, f3=bool(unlocked))
            if unlocked and self.star_shift is not None and slot_id == self.star_shift.slot_id:
                current = self.star_shift.current(database, role["id"], self.planet_id)
                slot.f4.append(current.element_id)
                slot.f5.append(current.element_value)
                slot.f6.append(current.base_id)
                slot.f7.append(current.base_value)
        return snapshot.SerializeToString()

    def upgrade(self, database, role, slot_id, *, starting_silver):
        """Apply one rank at the configured material and silver price.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            slot_id: Configured slot requested by the client.
            starting_silver: Configured wallet balance when no silver row exists.
        Returns:
            The new rank, changed Bag slots, state payload and silver balance if charged,
            or None for a refusal.
        Raises:
            IntegrityError: A rank, material or wallet write failed and needs rollback.
        """
        role_id = role["id"]
        slot = self.slots[slot_id]
        ranks = self.slot_ranks(database, role_id)
        rank = ranks.get(slot_id, 0) + 1
        if rank > slot.max_rank or not self.unlocked(role["level"], slot_id, ranks):
            return None
        silver = None
        if slot.silver_cost:
            balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver)
            if balance < slot.silver_cost:
                return None
            silver = balance - slot.silver_cost
        changes = spend_material(database, role_id, slot.item_id, slot.quantity)
        if changes is None:
            return None
        if silver is not None:
            save_wallet_balance(database, role_id, SILVER_COIN, silver)

        saved = database.execute(
            """
            INSERT INTO global_constellation_slots (character_id, planet_id, slot_id, rank) VALUES (?, ?, ?, ?)
            ON CONFLICT(character_id, planet_id, slot_id) DO UPDATE SET rank = excluded.rank
        """,
            (role_id, self.planet_id, slot_id, rank),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the validated Constellation upgrade")
        ranks[slot_id] = rank
        return rank, changes, self.snapshot(database, role, ranks), silver


def upgrade_request(payload, *, decoded=None):
    """Read one normal upgrade with an explicit zero blessing mode.

    Args:
        payload: Protobuf bytes without framing or transport encoding.
        decoded: Optional request model from the dispatcher.
    Returns:
        The requested slot ID, or None for malformed or unsupported requests.
    """
    args = unsigned_arguments(UPGRADE_SLOT, payload, 2, decoded=decoded)
    return args[0] if args and args[1] == 0 and positive_item_integer(args[0]) else None
