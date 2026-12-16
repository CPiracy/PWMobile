"""Mount appearances in the local wardrobe."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from sqlite3 import IntegrityError
from time import time

from pwm.game.global_costumes import BODY_FASHION_PART, costume_entry
from pwm.protocol.catalog import command_type, single_values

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

    def wardrobe_entry(self, *, deadline=None):
        """Return the nested fashion fields for the wardrobe and ownership notifications."""
        return {
            "f1": self.fashion_id,
            "f2": (self.expires_at or -1) if deadline is None else deadline,
            "f3": [index == self.color_index for index in range(self.color_count)],
            "f4": self.color_compose,
        }

    def packet(self, *, deadline=None):
        """Serialize one standalone wardrobe entry for stored snapshots."""
        return command_type(FASHION_ADD)(f1=self.wardrobe_entry(deadline=deadline)).f1.SerializeToString()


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
        transient_fashion: Session-only entry or a previously encoded wardrobe record.
        costumes: Owned body costume IDs, or a mapping of IDs to saved colors.
        equipped_costume: Selected body costume ID, or -1 when unequipped.
        costume_shown: Whether the selected costume is visible.
        aircraft_fashions: Owned aircraft FashionBase IDs using their default appearance.

    Returns:
        Encoded wardrobe collection and aligned lists of selections and visibility.
    """
    collection = command_type(FASHION_SYNC)(f1=[skin.wardrobe_entry() for skin in owned_skins])
    if isinstance(transient_fashion, bytes):
        collection.f1.add().ParseFromString(transient_fashion)
    elif transient_fashion is not None:
        collection.f1.add(**transient_fashion)
    body_costumes = (
        costumes.items() if isinstance(costumes, Mapping) else ((fashion_id, None) for fashion_id in (costumes or ()))
    )
    for fashion_id, color in body_costumes:
        collection.f1.add(**costume_entry(fashion_id, color))
    for fashion_id in aircraft_fashions:
        collection.f1.add(**costume_entry(fashion_id))
    selected = [(-1, False)] * FASHION_PART_COUNT
    selected[BODY_FASHION_PART] = (equipped_costume, costume_shown)
    for entry, shown in selected:
        collection.f2.append(entry)
        collection.f3.append(shown)
    return collection.SerializeToString()


def transient_mount_fashion(fashion_id, deadline):
    appearance = MountSkin(fashion_id, 0, 0, FASHION_COLOR_SLOTS).wardrobe_entry(deadline=deadline)
    unset = {"f1": -1, "f2": -1, "f3": -1}
    scheme = {"f1": unset, "f2": unset, "f3": unset, "f4": unset}
    return appearance | {
        "f6": [-1] * FREE_DYE_SCHEMES,
        "f7": [False] * FREE_DYE_SCHEMES,
        "f8": [scheme] * FREE_DYE_SCHEMES,
        "f9": -1,
    }


def mount_collected(auto_mount_id, current_mount_id=NO_MOUNT):
    return command_type(MOUNT_COLLECTED_FLAG)(f1=auto_mount_id, f2=current_mount_id).SerializeToString()


def mount_data(role_id, skin=None, *, default_color=False):
    packet = command_type(MOUNT_DATA)(f1=role_id, f2=NO_MOUNT)
    if skin is not None:
        packet.f2 = skin.auto_mount_id
        packet.f3 = skin.fashion_id
        packet.f4 = -1 if default_color else skin.color_compose
    return packet.SerializeToString()


def riding_mount_id(payload, *, command=MOUNT_MOUNT, decoded=None):
    fields = single_values(command, payload, decoded=decoded)
    if fields and fields.keys() == {1} and 0 < fields[1] < 2**31:
        return fields[1]
    return None


def charm_sync(owned_mount_charm):
    return command_type(SYNC_CHARM)(f1=owned_mount_charm, f2=0).SerializeToString()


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
