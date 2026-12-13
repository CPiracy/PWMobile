"""Maintain a prepared card across configured local formations."""

from dataclasses import dataclass
import sqlite3

from global_inventory import positive_item_integer
from global_missions import mission_is_turned_in
from global_wire import blob, integer, scalar_fields


CARD_OPERATION = 10498
SYNC_CARD = 11656
OPEN_CARD_FIELD = 1306
INITIAL = 0
EQUIP = 0
UNEQUIP = 1
RANK_UP = 4
RANKED_UP = 1
EQUIPPED = 4
UNEQUIPPED = 5
OPEN_ARRAY = 7
CLOSE_ARRAY = 8
BATTLEARRAY = 6
ORDINARY_SLOT_COUNT = 5
SLOT_COUNT = 6
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_card_formation_slot (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        array_idx INTEGER NOT NULL CHECK (array_idx IN (0, 1)),
        card_guid INTEGER NOT NULL,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 0 AND 4),
        PRIMARY KEY (character_id, array_idx)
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
        active_idx INTEGER NOT NULL CHECK (active_idx IN (-1, 0, 1))
    )
"""


def initialize(database):
    """Create card state tables and migrate saved single-array state.

    Args:
        database: Open SQLite connection inside the server startup transaction.

    Returns:
        None.

    Raises:
        sqlite3.Error: A schema migration or table creation fails.
    """
    slot_columns = {row[1] for row in database.execute("PRAGMA table_info(global_card_formation_slot)")}
    if slot_columns and "array_idx" not in slot_columns:
        database.execute("ALTER TABLE global_card_formation_slot RENAME TO global_card_formation_slot_legacy")
        database.execute(SCHEMA)
        database.execute("""
            INSERT INTO global_card_formation_slot (character_id, array_idx, card_guid, slot)
            SELECT character_id, 0, card_guid, slot FROM global_card_formation_slot_legacy
        """)
        database.execute("DROP TABLE global_card_formation_slot_legacy")
    else:
        database.execute(SCHEMA)

    active_sql = database.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'global_card_formation_active'"
    ).fetchone()
    normalized_sql = "".join(active_sql[0].lower().split()) if active_sql else ""
    if active_sql and "active_idxin(-1,0,1)" not in normalized_sql:
        database.execute(
            "ALTER TABLE global_card_formation_active RENAME TO global_card_formation_active_legacy"
        )
        database.execute(ACTIVE_SCHEMA)
        database.execute("""
            INSERT INTO global_card_formation_active (character_id, active_idx)
            SELECT character_id, active_idx FROM global_card_formation_active_legacy
        """)
        database.execute("DROP TABLE global_card_formation_active_legacy")
    else:
        database.execute(ACTIVE_SCHEMA)


@dataclass(frozen=True)
class CardFormation:
    """Define one role's authored card and its available position in each array."""

    role_id: int
    guid: int
    card_id: int
    slots: frozenset[int]
    array_count: int = 1
    upgrade_material_id: int | None = None
    upgrade_material_quantity: int = 0
    rank_material_guid: int | None = None
    reward_mission_id: int | None = None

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
        optional = {"upgrade", "array_count", "rank_material_guid", "reward_mission_id"}
        if not isinstance(config, dict) or config.keys() - optional != {"role_id", "guid", "card_id", "slots"}:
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
        array_count = config.get("array_count", 1)
        if type(array_count) is not int or array_count not in (1, 2):
            raise ValueError("Card formation array_count must be one or two")
        if "reward_mission_id" in config and not positive_item_integer(config["reward_mission_id"]):
            raise ValueError("Rune reward requires a positive mission ID")
        upgrade = config.get("upgrade")
        rank_material_guid = config.get("rank_material_guid")
        if "rank_material_guid" in config and (
            upgrade is not None or type(rank_material_guid) is not int
            or not 0 < rank_material_guid < 2**63 or rank_material_guid == config["guid"]
        ):
            raise ValueError("Rune rank requires a distinct material card GUID")
        if upgrade is None:
            material_id, quantity = None, 0
        elif (not isinstance(upgrade, dict) or upgrade.keys() != {"item_id", "quantity"}
              or not all(map(positive_item_integer, upgrade.values()))):
            raise ValueError("Card upgrade requires a positive material item and quantity")
        else:
            material_id, quantity = upgrade["item_id"], upgrade["quantity"]
        return cls(
            config["role_id"], config["guid"], config["card_id"], frozenset(slots), array_count,
            material_id, quantity, rank_material_guid, config.get("reward_mission_id"),
        )

    def available(self, database):
        """Check ownership against the committed quest reward.

        Args:
            database: Connection used to read or change the formation.

        Returns:
            Whether the configured role has earned the cards or starts with them.
        """
        return self.reward_mission_id is None or mission_is_turned_in(database, self.role_id, self.reward_mission_id)

    def requested_change(self, payload):
        """Accept placement or removal of the prepared card in a valid slot.

        Args:
            payload: Encoded client operation and formation coordinates.

        Returns:
            The operation, array index and slot, or None for a refusal.
        """
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 4: 0}))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        coordinates = [value for tag, value in fields if tag == 4]
        if (len(fields) == 4 and values.get(1) in (EQUIP, UNEQUIP) and values.get(2) == self.guid
                and len(coordinates) == 2 and coordinates[0] in range(self.array_count)
                and coordinates[1] in self.slots):
            return values[1], coordinates[0], coordinates[1]
        return None

    def requested_active_array(self, payload):
        """Decode a native open or close operation for a configured array.

        The client can write an explicit zero card GUID because an array
        operation selects a formation without acting on an individual card.

        Args:
            payload: Encoded operation and formation index.

        Returns:
            The operation and index, or None for a different request.
        """
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 4: 0}))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        if len(fields) != len(values) or values.pop(2, 0) != 0:
            return None
        if (values.keys() == {1, 4} and values[1] in (OPEN_ARRAY, CLOSE_ARRAY)
                and values[4] in range(self.array_count)):
            return values[1], values[4]
        return None

    def requests_rank_up(self, payload):
        """Match the native rank request for the configured Rune and its duplicate.

        Args:
            payload: Encoded card operation with the target and material GUIDs.

        Returns:
            Whether the packet matches the prepared rank operation.
        """
        if self.rank_material_guid is None:
            return False
        try:
            fields = sorted(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
        except (IndexError, ValueError):
            return False
        return fields == [(1, RANK_UP), (2, self.guid), (3, self.rank_material_guid)]

    def save_rank(self, database):
        """Save the first rank in the caller's write transaction."""
        saved = database.execute("""
            INSERT INTO global_card_formation_rank (character_id, card_guid, rank) VALUES (?, ?, 1)
        """, (self.role_id, self.guid))
        if saved.rowcount != 1:
            raise sqlite3.IntegrityError("Could not save the card rank")

    def active_index(self, database):
        """Resolve the stored active array within the configured profile.

        Args:
            database: World database used to read the saved array index.

        Returns:
            The saved index when configured, zero for an unavailable saved index, or -1 when closed.
        """
        row = database.execute(
            "SELECT active_idx FROM global_card_formation_active WHERE character_id = ?",
            (self.role_id,),
        ).fetchone()
        active_idx = row[0] if row is not None else 0
        return active_idx if active_idx == -1 or active_idx in range(self.array_count) else 0

    def card_rank(self, database):
        """Return the rank of the prepared card.

        Args:
            database: World database in the caller's transaction.
        Returns:
            The saved rank or zero with an upgrade configured, otherwise the prepared rank of one.
        """
        if self.upgrade_material_id is None and self.rank_material_guid is None:
            return 1
        row = database.execute("""
            SELECT rank FROM global_card_formation_rank WHERE character_id = ? AND card_guid = ?
        """, (self.role_id, self.guid)).fetchone()
        return row[0] if row is not None else 0

    def snapshot(self, database, *, change=None, active_change=None, rank_up=False):
        """Encode the current formation after committing any requested change.

        Args:
            database: World database in the caller's transaction.
            change: Validated placement or removal with its array index, or None to restore state.
            active_change: Validated open or close operation for a configured array.
            rank_up: Whether to consume the prepared duplicate and save the first rank.

        Returns:
            Encoded cards and slots, or None if unavailable or refused.

        Raises:
            sqlite3.Error: SQLite could not record or read the placement.
        """
        if not self.available(database):
            return None
        sync_type = INITIAL
        rank = self.card_rank(database)
        if rank_up:
            if self.rank_material_guid is None or rank:
                return None
            self.save_rank(database)
            rank = 1
            sync_type = RANKED_UP
        active_idx = self.active_index(database)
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
            operation, array_idx, slot = change
            if operation == EQUIP:
                database.execute("""
                    INSERT INTO global_card_formation_slot (character_id, array_idx, card_guid, slot)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(character_id, array_idx) DO UPDATE
                    SET card_guid = excluded.card_guid, slot = excluded.slot
                    WHERE card_guid <> excluded.card_guid OR slot <> excluded.slot
                """, (self.role_id, array_idx, self.guid, slot))
                sync_type = EQUIPPED
            else:
                removed = database.execute("""
                    DELETE FROM global_card_formation_slot
                    WHERE character_id = ? AND array_idx = ? AND card_guid = ? AND slot = ?
                """, (self.role_id, array_idx, self.guid, slot))
                if removed.rowcount != 1:
                    return None
                sync_type = UNEQUIPPED
        rows = database.execute("""
            SELECT array_idx, slot FROM global_card_formation_slot
            WHERE character_id = ? AND card_guid = ?
        """, (self.role_id, self.guid)).fetchall()
        selected_slots = {array_idx: slot for array_idx, slot in rows if slot in self.slots}
        card = (integer(1, self.guid) + integer(2, self.card_id) + integer(3, rank)
                + integer(4, 1) + integer(6, 1))
        arrays = b"".join(
            blob(2, b"".join(integer(1, self.guid if index == selected_slots.get(array_idx) else 0)
                              for index in range(SLOT_COUNT)))
            for array_idx in range(self.array_count)
        )
        cards = blob(1, card)
        if self.rank_material_guid is not None and not rank:
            material = (integer(1, self.rank_material_guid) + integer(2, self.card_id) + integer(3, 0)
                        + integer(4, 1) + integer(6, 1))
            cards += blob(1, material)
        return cards + arrays + integer(3, active_idx) + integer(4, 0) + integer(5, sync_type)
