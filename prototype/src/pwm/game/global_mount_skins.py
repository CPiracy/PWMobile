"""Mount appearances in the local wardrobe."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from sqlite3 import IntegrityError
from time import time

from pwm.game.global_costumes import BODY_FASHION_PART, costume_entry
from pwm.protocol.global_wire import blob, integer, scalar_fields

FASHION_SYNC = 10431
FASHION_ADD = 13062
FASHION_DELETE = 10912
FASHION_COLOR = 11727
FASHION_PART_COUNT = 9
MOUNT_FASHION_PART = 7
MOUNT_DATA = 12299
MOUNT_COLLECTED_FLAG = 12336
MOUNT_MOUNT = 12826
MOUNT_UNMOUNT = 11064
MOUNT_MARK = 12139
MOUNT_MARK_RESULT = 12373
NO_MOUNT = -1
SYNC_CHARM = 12366
FASHION_COLOR_SLOTS = 50
FREE_DYE_SCHEMES = 5
MOUNT_SKIN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mount_skins (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        fashion_id INTEGER NOT NULL,
        color_index INTEGER NOT NULL,
        color_id INTEGER NOT NULL,
        color_count INTEGER NOT NULL,
        auto_mount_id INTEGER NOT NULL DEFAULT 0,
        charm_value INTEGER NOT NULL DEFAULT 0,
        riding INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (character_id, fashion_id)
    )
"""


@dataclass(frozen=True)
class MountSkin:
    fashion_id: int
    color_index: int
    color_id: int
    color_count: int
    auto_mount_id: int = 0
    charm_value: int = 0
    riding: bool = False
    expires_at: int = 0

    @property
    def color_compose(self):
        return 100000000 + self.color_id

    def packet(self, *, deadline=None):
        """Encode one wardrobe entry with its selected texture and deadline.

        Args:
            deadline: Optional deadline override for a session-only appearance.

        Returns:
            Encoded wardrobe entry.
        """
        if deadline is None:
            deadline = self.expires_at or -1
        ownership = integer(1, self.fashion_id) + integer(2, deadline)
        colors = b"".join(integer(3, index == self.color_index) for index in range(self.color_count))
        return ownership + colors + integer(4, self.color_compose)


@dataclass(frozen=True)
class MountSkinDefinition:
    colors: tuple[int, ...]
    mount_id: int = 0
    charm_value: int = 0
    color_charm_values: tuple[int, ...] = ()


def fashion_sync(
    owned_skins, *, transient_fashion=None, costumes=(), equipped_costume=-1, costume_shown=False, aircraft_fashions=()
):
    """Encode the owned wardrobe and the current selection by part.

    Args:
        owned_skins: Permanent and timed mount appearances.
        transient_fashion: Encoded session-only mount appearance, if any.
        costumes: Owned body costume IDs, or a mapping of IDs to saved colors.
        equipped_costume: Selected body costume ID, or -1 when unequipped.
        costume_shown: Whether the selected costume is visible.
        aircraft_fashions: Owned aircraft FashionBase IDs using their default appearance.

    Returns:
        Encoded wardrobe collection and aligned lists of selections and visibility.
    """
    collection = b"".join(blob(1, skin.packet()) for skin in owned_skins)
    if transient_fashion is not None:
        collection += blob(1, transient_fashion)
    body_costumes = (
        costumes.items() if isinstance(costumes, Mapping) else ((fashion_id, None) for fashion_id in (costumes or ()))
    )
    collection += b"".join(blob(1, costume_entry(fashion_id, color)) for fashion_id, color in body_costumes)
    collection += b"".join(blob(1, costume_entry(fashion_id)) for fashion_id in aircraft_fashions)
    selected = [(-1, False)] * FASHION_PART_COUNT
    selected[BODY_FASHION_PART] = (equipped_costume, costume_shown)
    return (
        collection
        + b"".join(integer(2, entry) for entry, _ in selected)
        + b"".join(integer(3, shown) for _, shown in selected)
    )


def transient_mount_fashion(fashion_id, deadline):
    appearance = MountSkin(fashion_id, 0, 0, FASHION_COLOR_SLOTS).packet(deadline=deadline)
    unset_color = b"".join(integer(field, -1) for field in range(1, 4))
    empty_scheme = b"".join(blob(field, unset_color) for field in range(1, 5))
    return (
        appearance
        + integer(6, -1) * FREE_DYE_SCHEMES
        + integer(7, False) * FREE_DYE_SCHEMES
        + blob(8, empty_scheme) * FREE_DYE_SCHEMES
        + integer(9, -1)
    )


def mount_collected(auto_mount_id, current_mount_id=NO_MOUNT):
    return integer(1, auto_mount_id) + integer(2, current_mount_id)


def mount_appearance(skin):
    if skin is None:
        return b""
    appearance = integer(58, skin.fashion_id) + integer(59, skin.color_compose)
    return integer(7, skin.auto_mount_id) + appearance if skin.riding else appearance


def mount_data(role_id, skin=None, *, default_color=False):
    packet = integer(1, role_id)
    if skin is None:
        return packet + integer(2, NO_MOUNT)
    return (
        packet
        + integer(2, skin.auto_mount_id)
        + integer(3, skin.fashion_id)
        + integer(4, -1 if default_color else skin.color_compose)
    )


def riding_mount_id(payload):
    try:
        ((field, value),) = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return value if field == 1 and type(value) is int and 0 < value < 2**31 else None


def charm_sync(owned_mount_charm):
    return integer(1, owned_mount_charm) + integer(2, 0)


def parse_mount_skin_profile(raw):
    """Read wardrobe metadata and legacy FashionColorTexture color lists."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("Mount skin profile requires a nonempty object")
    definitions = {}
    for key, entry in raw.items():
        colors = entry.get("colors") if isinstance(entry, dict) else entry
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or not 1 <= int(key) < 2**31
            or not isinstance(colors, list)
            or not 1 <= len(colors) <= 50
            or any(type(color) is not int or not -1 <= color < 50 for color in colors)
            or all(color == -1 for color in colors)
        ):
            raise ValueError("Invalid mount skin FashionBase ID or color array")
        if isinstance(entry, list):
            definitions[int(key)] = MountSkinDefinition(tuple(colors))
            continue
        if entry.keys() != {"colors", "mount_id", "charm_value", "color_charm_values"}:
            raise ValueError("Invalid mount skin metadata fields")
        mount_id, charm_value = entry["mount_id"], entry["charm_value"]
        color_charms = entry["color_charm_values"]
        if (
            type(mount_id) is not int
            or not 0 < mount_id < 2**31
            or not isinstance(color_charms, list)
            or len(color_charms) != len(colors)
            or any(type(charm) is not int or not 0 <= charm < 2**31 for charm in (charm_value, *color_charms))
            or charm_value + max(color_charms) >= 2**31
        ):
            raise ValueError("Invalid mount ID or wardrobe charm values")
        definitions[int(key)] = MountSkinDefinition(tuple(colors), mount_id, charm_value, tuple(color_charms))
    return definitions


def create_mount_skin_schema(database):
    """Create the wardrobe and migrate existing permanent ownership.

    Args:
        database: Connection in the schema initialization transaction.
    """
    database.execute(MOUNT_SKIN_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_mount_skins)")}
    for column in ("auto_mount_id", "charm_value", "riding", "expires_at"):
        if column not in columns:
            database.execute(f"ALTER TABLE global_mount_skins ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")


def collect_mount_skin(database, role_id, skin, *, now=None):
    """Grant an appearance when it is absent or its previous ownership expired.

    Args:
        database: An open write transaction for the role's wardrobe.
        role_id: Character receiving the appearance.
        skin: Appearance and optional absolute expiration to store.
        now: Current time in seconds, defaulting to the system clock.

    Returns:
        Whether the appearance was granted.
    """
    now = int(time()) if now is None else now
    collected = (
        database.execute(
            """
        INSERT INTO global_mount_skins (character_id, fashion_id, color_index, color_id, color_count,
                                        auto_mount_id, charm_value, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (character_id, fashion_id) DO UPDATE SET
            color_index = excluded.color_index, color_id = excluded.color_id, color_count = excluded.color_count,
            auto_mount_id = excluded.auto_mount_id, charm_value = excluded.charm_value,
            expires_at = excluded.expires_at, riding = 0
        WHERE global_mount_skins.expires_at != 0 AND global_mount_skins.expires_at <= ?
    """,
            (
                role_id,
                skin.fashion_id,
                skin.color_index,
                skin.color_id,
                skin.color_count,
                skin.auto_mount_id,
                skin.charm_value,
                skin.expires_at,
                now,
            ),
        ).rowcount
        == 1
    )
    if collected and skin.auto_mount_id:
        database.execute(
            """
            UPDATE global_mount_skins SET auto_mount_id = 0, riding = 0
            WHERE character_id = ? AND fashion_id != ? AND auto_mount_id != 0
        """,
            (role_id, skin.fashion_id),
        )
    return collected


def load_mount_skins(database, role_id, *, now=None):
    """Read the character's currently owned appearances.

    Args:
        database: Connection used to read the wardrobe.
        role_id: Character whose wardrobe is requested.
        now: Current time in seconds, defaulting to the system clock.

    Returns:
        Active wardrobe entries ordered by appearance ID.
    """
    now = int(time()) if now is None else now
    return [
        MountSkin(*row)
        for row in database.execute(
            """
        SELECT fashion_id, color_index, color_id, color_count, auto_mount_id, charm_value, riding, expires_at
        FROM global_mount_skins
        WHERE character_id = ? AND (expires_at = 0 OR expires_at > ?) ORDER BY fashion_id
    """,
            (role_id, now),
        )
    ]


def mark_owned_mount(database, role_id, mount_id, mount_ids_by_fashion, *, now=None):
    """Select one owned appearance without changing the riding state.

    The client sends a mount ID rather than a wardrobe entry. Select a new
    appearance only when that ID resolves to exactly one owned entry.

    Args:
        database: An open write transaction for the role's wardrobe.
        role_id: The selected character.
        mount_id: The mount selected by the client.
        mount_ids_by_fashion: Configured mount IDs keyed by wardrobe entry.
        now: Current time in seconds, defaulting to the system clock.

    Returns:
        The selected appearance, or None when the selection is unavailable.

    Raises:
        IntegrityError: The selected appearance could not be saved.
    """
    now = int(time()) if now is None else now
    owned = load_mount_skins(database, role_id, now=now)
    current = next((skin for skin in owned if skin.auto_mount_id), None)
    if current is not None:
        if current.auto_mount_id == mount_id:
            return current
        if current.riding:
            return None
    matches = [skin for skin in owned if mount_ids_by_fashion.get(skin.fashion_id) == mount_id]
    if len(matches) != 1:
        return None
    (selected,) = matches
    previous_selections = database.execute(
        """
        SELECT COUNT(*) FROM global_mount_skins
        WHERE character_id = ? AND fashion_id != ? AND auto_mount_id != 0
    """,
        (role_id, selected.fashion_id),
    ).fetchone()[0]
    saved = database.execute(
        """
        UPDATE global_mount_skins
        SET auto_mount_id = CASE WHEN fashion_id = ? THEN ? ELSE 0 END, riding = 0
        WHERE character_id = ? AND (fashion_id = ? OR auto_mount_id != 0)
    """,
        (selected.fashion_id, mount_id, role_id, selected.fashion_id),
    )
    if saved.rowcount != previous_selections + 1:
        raise IntegrityError("Could not save the selected mount")
    return replace(selected, auto_mount_id=mount_id)


def update_mount_riding(database, role_id, mount_id, riding, *, now=None):
    """Change riding state only while the selected appearance is still owned.

    Args:
        database: An open write transaction for the role's wardrobe.
        role_id: Character selecting the appearance.
        mount_id: Configured mount ID selected by the client.
        riding: Whether the character is mounting or dismounting.
        now: Current time in seconds, defaulting to the system clock.

    Returns:
        The updated appearance, or None when it is absent or expired.
    """
    now = int(time()) if now is None else now
    updated = database.execute(
        """
        UPDATE global_mount_skins SET riding = ?
        WHERE character_id = ? AND auto_mount_id = ? AND riding != ?
          AND (expires_at = 0 OR expires_at > ?)
        RETURNING fashion_id, color_index, color_id, color_count, auto_mount_id, charm_value, riding, expires_at
    """,
        (riding, role_id, mount_id, riding, now),
    ).fetchone()
    return MountSkin(*updated) if updated is not None else None
