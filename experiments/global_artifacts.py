"""Owned artifact packs and equipment selection for an authored Global profile."""

from dataclasses import dataclass

from global_inventory import MAX_ITEM_INTEGER, positive_item_integer
from global_wire import blob, integer, scalar_fields


EQUIP_ARTIFACT = 12688
ARTIFACT_EQUIPPED = 12673
ARTIFACT_PACK = 11127
NO_ARTIFACT = -1
SYNC_ALL = 0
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
)


@dataclass(frozen=True)
class Artifact:
    """Define the equip threshold and visible metadata for one authored artifact."""

    minimum_level: int
    quality: int
    color: int
    base_level: int


@dataclass(frozen=True)
class ArtifactPack:
    """Define the dedicated pack capacity and the configured artifact catalog."""

    capacity: int
    artifacts: dict[int, Artifact]

    @classmethod
    def parse(cls, config):
        """Parse the optional authored artifact profile.

        Args:
            config: Pack capacity and artifact definitions keyed by decimal ID.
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
            if (not isinstance(row, dict) or row.keys() != {"minimum_level", "quality", "color", "base_level"}
                    or not positive_item_integer(row["minimum_level"])
                    or any(type(value) is not int or not 0 <= value <= MAX_ITEM_INTEGER for value in row.values())):
                raise ValueError("Artifact requires a minimum level, quality, color and base level")
            artifacts[int(key)] = Artifact(**row)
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
            SELECT p.pack_pos, p.data_id, s.pack_pos IS NOT NULL
            FROM global_artifact_pack p LEFT JOIN global_active_artifact s
              ON p.character_id = s.character_id AND p.pack_pos = s.pack_pos
            WHERE p.character_id = ? AND p.pack_pos < ? ORDER BY p.pack_pos
        """, (role_id, self.capacity))
        for position, data_id, selected in rows:
            if (artifact := self.artifacts.get(data_id)) is None:
                continue
            fields = ((1, data_id), (2, artifact.quality), (3, artifact.color), (6, position),
                      (7, artifact.base_level), (8, NO_ARTIFACT))
            snapshot.extend(blob(1, b"".join(integer(field, value) for field, value in fields)))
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


def equip_request(payload):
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
