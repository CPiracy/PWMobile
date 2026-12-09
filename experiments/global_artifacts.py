"""Owned artifact packs and equipment selection for an authored Global profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import MAX_ITEM_INTEGER, consume_item_stack, load_bag, positive_item_integer
from global_wire import blob, integer, scalar_fields


EQUIP_ARTIFACT = 12688
UPGRADE_ARTIFACT = 12503
ARTIFACT_EQUIPPED = 12673
ARTIFACT_PACK = 11127
NO_ARTIFACT = -1
SYNC_ALL = 0
UPDATE_ONE = 1
ARTIFACT_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS global_artifact_pack (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        pack_pos INTEGER NOT NULL CHECK (pack_pos >= 0),
        data_id INTEGER NOT NULL CHECK (data_id > 0),
        PRIMARY KEY (character_id, pack_pos)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_active_artifact (
        character_id INTEGER PRIMARY KEY,
        pack_pos INTEGER NOT NULL,
        FOREIGN KEY (character_id, pack_pos)
            REFERENCES global_artifact_pack (character_id, pack_pos) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_artifact_levels (
        character_id INTEGER NOT NULL,
        pack_pos INTEGER NOT NULL,
        base_level INTEGER NOT NULL CHECK (base_level BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, pack_pos),
        FOREIGN KEY (character_id, pack_pos)
            REFERENCES global_artifact_pack (character_id, pack_pos) ON DELETE CASCADE
    )
    """,
)


@dataclass(frozen=True)
class UpgradeMaterial:
    """Define the Bag material price of one authored base-level upgrade."""

    item_id: int
    quantity: int


@dataclass(frozen=True)
class Artifact:
    """Define the equip threshold and visible metadata for one authored artifact."""

    minimum_level: int
    quality: int
    color: int
    base_level: int
    upgrade_material: UpgradeMaterial | None

    def pack_entry(self, data_id, position, base_level):
        """Encode one position and its visible artifact properties.

        Args:
            data_id: Authored artifact identifier.
            position: Zero-based position in the role's artifact pack.
            base_level: Persisted level, or None to use the authored initial value.
        Returns:
            The nested artifact entry wrapped in the pack's repeated tag 1.
        """
        level = self.base_level if base_level is None else base_level
        fields = ((1, data_id), (2, self.quality), (3, self.color), (6, position),
                  (7, level), (8, NO_ARTIFACT))
        return blob(1, b"".join(integer(field, value) for field, value in fields))


@dataclass(frozen=True)
class ArtifactPack:
    """Define the dedicated pack capacity and the configured artifact catalog."""

    capacity: int
    artifacts: dict[int, Artifact]

    @classmethod
    def parse(cls, config, bag):
        """Parse the optional authored artifact profile.

        Args:
            config: Pack capacity and artifact definitions keyed by decimal ID.
            bag: Optional backpack profile supplying authored upgrade materials.
        Returns:
            A configured artifact pack or None when disabled.
        Raises:
            ValueError: The capacity, catalog IDs or artifact definitions are invalid.
        """
        if config is None:
            return None
        if (not isinstance(config, dict) or config.keys() != {"capacity", "artifacts"}
                or not positive_item_integer(config["capacity"])
                or not isinstance(config["artifacts"], dict) or not config["artifacts"]):
            raise ValueError("Artifact profile requires a positive capacity and a catalog")
        artifacts = {}
        for key, row in config["artifacts"].items():
            if (not isinstance(key, str) or not 1 <= len(key) <= 10
                    or not key.isascii() or not key.isdecimal() or key.startswith("0")
                    or not positive_item_integer(int(key))):
                raise ValueError("Invalid artifact data ID")
            if (not isinstance(row, dict)
                    or row.keys() - {"upgrade_material"} != {"minimum_level", "quality", "color", "base_level"}
                    or not positive_item_integer(row["minimum_level"])
                    or any(type(row[field]) is not int or not 0 <= row[field] <= MAX_ITEM_INTEGER
                           for field in ("quality", "color", "base_level"))):
                raise ValueError("Artifact requires a minimum level, quality, color and base level")
            if (material := row.get("upgrade_material")) is not None:
                if (bag is None or not isinstance(material, dict) or material.keys() != {"item_id", "quantity"}
                        or not all(map(positive_item_integer, material.values()))
                        or material["item_id"] not in bag.items or row["base_level"] == MAX_ITEM_INTEGER):
                    raise ValueError("Artifact upgrade requires a configured Bag item, quantity and an upgradeable level")
                material = UpgradeMaterial(**material)
            artifacts[int(key)] = Artifact(**(row | {"upgrade_material": material}))
        return cls(config["capacity"], artifacts)

    def snapshot(self, database, role_id):
        """Encode the current artifact pack and active position for scene entry.

        Args:
            database: Connection containing the saved artifact pack and selection.
            role_id: Current role whose account ownership has been checked.
        Returns:
            A full artifact pack payload.
        """
        snapshot = bytearray()
        active = NO_ARTIFACT
        rows = database.execute("""
            SELECT p.pack_pos, p.data_id, s.pack_pos IS NOT NULL, l.base_level
            FROM global_artifact_pack p LEFT JOIN global_active_artifact s
              ON p.character_id = s.character_id AND p.pack_pos = s.pack_pos
            LEFT JOIN global_artifact_levels l ON p.character_id = l.character_id AND p.pack_pos = l.pack_pos
            WHERE p.character_id = ? AND p.pack_pos < ? ORDER BY p.pack_pos
        """, (role_id, self.capacity))
        for position, data_id, selected, level in rows:
            if (artifact := self.artifacts.get(data_id)) is None:
                continue
            snapshot.extend(artifact.pack_entry(data_id, position, level))
            if selected:
                active = position
        return bytes(snapshot) + integer(2, SYNC_ALL) + integer(3, active) + integer(4, self.capacity)

    def equip(self, database, role, position):
        """Select an eligible artifact from the current role's dedicated pack.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            position: Validated position in the configured pack.
        Returns:
            True when the active position changed.
        """
        row = database.execute("""
            SELECT data_id FROM global_artifact_pack WHERE character_id = ? AND pack_pos = ?
        """, (role["id"], position)).fetchone()
        artifact = self.artifacts.get(row[0]) if row is not None else None
        if artifact is None or role["level"] < artifact.minimum_level:
            return False
        return database.execute("""
            INSERT INTO global_active_artifact (character_id, pack_pos) VALUES (?, ?)
            ON CONFLICT (character_id) DO UPDATE SET pack_pos = excluded.pack_pos
            WHERE global_active_artifact.pack_pos <> excluded.pack_pos
        """, (role["id"], position)).rowcount == 1

    def upgrade(self, database, role, position):
        """Spend the authored material and persist one base-level increase.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            position: Validated position in the configured pack.
        Returns:
            Changed Bag slots and the one-entry update payload, or None on refusal.
        Raises:
            IntegrityError: A Bag or base-level write failed and needs rollback.
        """
        role_id = role["id"]
        row = database.execute("""
            SELECT p.data_id, l.base_level FROM global_artifact_pack p LEFT JOIN global_artifact_levels l
              ON p.character_id = l.character_id AND p.pack_pos = l.pack_pos
            WHERE p.character_id = ? AND p.pack_pos = ?
        """, (role_id, position)).fetchone()
        if row is None or row["base_level"] is not None:
            return None
        data_id = row["data_id"]
        artifact = self.artifacts.get(data_id)
        if artifact is None or artifact.upgrade_material is None or role["level"] < artifact.minimum_level:
            return None
        material = artifact.upgrade_material
        stacks = [(slot, stack) for slot, stack in load_bag(database, role_id).items()
                  if stack.item_id == material.item_id]
        if sum(stack.quantity for _, stack in stacks) < material.quantity:
            return None
        changes = {}
        remaining = material.quantity
        for slot, stack in stacks:
            amount = min(remaining, stack.quantity)
            changes.update(consume_item_stack(database, role_id, slot, stack, amount))
            remaining -= amount
            if not remaining:
                break

        level = artifact.base_level + 1
        saved = database.execute("""
            INSERT INTO global_artifact_levels (character_id, pack_pos, base_level) VALUES (?, ?, ?)
        """, (role_id, position, level))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the checked artifact base-level increase")
        active = database.execute("""
            SELECT p.pack_pos, p.data_id FROM global_active_artifact s JOIN global_artifact_pack p
              ON s.character_id = p.character_id AND s.pack_pos = p.pack_pos
            WHERE s.character_id = ? AND p.pack_pos < ?
        """, (role_id, self.capacity)).fetchone()
        equipped = active[0] if active is not None and active[1] in self.artifacts else NO_ARTIFACT
        return changes, artifact.pack_entry(data_id, position, level) + integer(2, UPDATE_ONE) + integer(3, equipped)


def pack_position_request(payload):
    """Accept an explicitly supplied nonnegative artifact pack position.

    Args:
        payload: Protobuf bytes without framing or transport encoding.
    Returns:
        The requested position, or None for malformed or unsupported requests.
    """
    try:
        (_, position), = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return position if position <= MAX_ITEM_INTEGER else None
