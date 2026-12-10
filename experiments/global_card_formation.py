"""Maintain a prepared card and its position in one local formation."""

from dataclasses import dataclass

from global_inventory import positive_item_integer
from global_wire import blob, integer, scalar_fields


CARD_OPERATION = 10498
SYNC_CARD = 11656
INITIAL = 0
EQUIP = 0
UNEQUIP = 1
EQUIPPED = 4
UNEQUIPPED = 5
OPEN_ARRAY = 7
CLOSE_ARRAY = 8
BATTLEARRAY = 6
ORDINARY_SLOT_COUNT = 5
SLOT_COUNT = 6
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_card_formation_slot (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        card_guid INTEGER NOT NULL,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 4)
    )
"""
RANK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_card_formation_rank (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        card_guid INTEGER NOT NULL,
        rank INTEGER NOT NULL CHECK (rank = 1),
        PRIMARY KEY (character_id, card_guid)
    )
"""
ACTIVE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_card_formation_active (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        active_idx INTEGER NOT NULL CHECK (active_idx IN (-1, 0))
    )
"""


@dataclass(frozen=True)
class CardFormation:
    """Define the card owned by one role and its available ordinary slots."""

    role_id: int
    guid: int
    card_id: int
    slots: frozenset[int]
    upgrade_material_id: int | None = None
    upgrade_material_quantity: int = 0

    @classmethod
    def parse(cls, config):
        """Validate the authored card and permitted positions before listening.

        Args:
            config: JSON object for a single prepared card, or None to disable it.

        Returns:
            The configured formation, or None if disabled.

        Raises:
            ValueError: A role, card identifier, or declared slot is invalid.
        """
        if config is None:
            return None
        if not isinstance(config, dict) or config.keys() - {"upgrade"} != {"role_id", "guid", "card_id", "slots"}:
            raise ValueError("Card formation requires role_id, guid, card_id and slots")
        for field in ("role_id", "guid", "card_id"):
            limit = 2**31 if field == "card_id" else 2**63
            if type(config[field]) is not int or not 0 < config[field] < limit:
                raise ValueError(f"Invalid card formation {field}")
        slots = config["slots"]
        if not isinstance(slots, list) or not slots or any(
            type(slot) is not int or slot not in range(ORDINARY_SLOT_COUNT) for slot in slots
        ) or len(set(slots)) != len(slots):
            raise ValueError("Card formation requires distinct ordinary slots")
        upgrade = config.get("upgrade")
        if upgrade is None:
            material_id, quantity = None, 0
        elif (not isinstance(upgrade, dict) or upgrade.keys() != {"item_id", "quantity"}
              or not all(map(positive_item_integer, upgrade.values()))):
            raise ValueError("Card upgrade requires a positive material item and quantity")
        else:
            material_id, quantity = upgrade["item_id"], upgrade["quantity"]
        return cls(config["role_id"], config["guid"], config["card_id"], frozenset(slots), material_id, quantity)

    def requested_change(self, payload):
        """Accept placement or removal of the prepared card in a valid slot.

        Args:
            payload: Encoded client operation and formation coordinates.

        Returns:
            The operation and slot in formation zero, or None for a refusal.
        """
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 4: 0}))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        coordinates = [value for tag, value in fields if tag == 4]
        if (len(fields) == 4 and values.get(1) in (EQUIP, UNEQUIP) and values.get(2) == self.guid
                and len(coordinates) == 2 and coordinates[0] == 0 and coordinates[1] in self.slots):
            return values[1], coordinates[1]
        return None

    def requested_active_array(self, payload):
        """Decode the native open or close operation for the authored array zero."""
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 4: 0}))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        if (len(fields) == 2 and len(values) == 2 and set(values) == {1, 4}
                and values[1] in (OPEN_ARRAY, CLOSE_ARRAY) and values[4] == 0):
            return values[1], values[4]
        return None

    def snapshot(self, database, *, change=None, active_change=None):
        """Encode the current formation after committing any requested change.

        Args:
            database: World database in the caller's transaction.
            change: Validated placement or removal, or None when restoring the formation.
            active_change: Validated open or close operation for array zero.

        Returns:
            Encoded card information and six slot positions, or None for a stale removal.

        Raises:
            sqlite3.Error: SQLite could not record or read the placement.
        """
        sync_type = INITIAL
        active_row = database.execute(
            "SELECT active_idx FROM global_card_formation_active WHERE character_id = ?",
            (self.role_id,),
        ).fetchone()
        active_idx = active_row[0] if active_row is not None else 0
        if active_change is not None:
            operation, array_idx = active_change
            if operation == CLOSE_ARRAY and active_idx != array_idx:
                return None
            next_active_idx = array_idx if operation == OPEN_ARRAY else -1
            if next_active_idx != active_idx:
                saved = database.execute("""
                    INSERT INTO global_card_formation_active (character_id, active_idx) VALUES (?, ?)
                    ON CONFLICT (character_id) DO UPDATE SET active_idx = excluded.active_idx
                """, (self.role_id, next_active_idx))
                if saved.rowcount != 1:
                    return None
            active_idx = next_active_idx
            sync_type = BATTLEARRAY
        if change is not None:
            operation, slot = change
            if operation == EQUIP:
                database.execute("""
                    INSERT INTO global_card_formation_slot (character_id, card_guid, slot) VALUES (?, ?, ?)
                    ON CONFLICT(character_id) DO UPDATE SET card_guid = excluded.card_guid, slot = excluded.slot
                    WHERE card_guid <> excluded.card_guid OR slot <> excluded.slot
                """, (self.role_id, self.guid, slot))
                sync_type = EQUIPPED
            else:
                removed = database.execute("""
                    DELETE FROM global_card_formation_slot WHERE character_id = ? AND card_guid = ? AND slot = ?
                """, (self.role_id, self.guid, slot))
                if removed.rowcount != 1:
                    return None
                sync_type = UNEQUIPPED
        row = database.execute("""
            SELECT slot FROM global_card_formation_slot WHERE character_id = ? AND card_guid = ?
        """, (self.role_id, self.guid)).fetchone()
        selected = row[0] if row is not None and row[0] in self.slots else None
        card = integer(1, self.guid) + integer(2, self.card_id) + integer(3, 1) + integer(4, 1) + integer(6, 1)
        formation = b"".join(integer(1, self.guid if index == selected else 0) for index in range(SLOT_COUNT))
        return blob(1, card) + blob(2, formation) + integer(3, active_idx) + integer(4, 0) + integer(5, sync_type)
