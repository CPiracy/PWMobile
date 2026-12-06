"""Permanent mount appearances in the Global wardrobe."""

from dataclasses import dataclass

from global_wire import blob, integer


FASHION_SYNC = 10431
FASHION_ADD = 13062
FASHION_PART_COUNT = 9
MOUNT_SKIN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mount_skins (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        fashion_id INTEGER NOT NULL,
        color_index INTEGER NOT NULL,
        color_id INTEGER NOT NULL,
        color_count INTEGER NOT NULL,
        PRIMARY KEY (character_id, fashion_id)
    )
"""


@dataclass(frozen=True)
class MountSkin:
    fashion_id: int
    color_index: int
    color_id: int
    color_count: int

    def packet(self):
        """Encode one permanent _FASHION entry with the selected texture."""
        ownership = integer(1, self.fashion_id) + integer(2, -1)
        colors = b"".join(integer(3, index == self.color_index) for index in range(self.color_count))
        return ownership + colors + integer(4, 100000000 + self.color_id)


def fashion_sync(owned_skins):
    """Encode the owned wardrobe and the client's defaults for unequipped parts."""
    collection = b"".join(blob(1, skin.packet()) for skin in owned_skins)
    return collection + integer(2, -1) * FASHION_PART_COUNT + integer(3, False) * FASHION_PART_COUNT


def parse_mount_skin_colors(raw):
    """Validate an exported FashionBase ID to FashionColorTexture color array."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("Mount skin colors require a nonempty object")
    colors_by_id = {}
    for key, colors in raw.items():
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal() or key.startswith("0")
                or not 1 <= int(key) < 2**31 or not isinstance(colors, list) or not 1 <= len(colors) <= 50
                or any(type(color) is not int or not -1 <= color < 50 for color in colors)
                or all(color == -1 for color in colors)):
            raise ValueError("Invalid mount skin FashionBase ID or color array")
        colors_by_id[int(key)] = tuple(colors)
    return colors_by_id


def collect_mount_skin(database, role_id, skin):
    """Record the first ownership of a mount skin in the caller's transaction."""
    return database.execute("""
        INSERT INTO global_mount_skins (character_id, fashion_id, color_index, color_id, color_count)
        VALUES (?, ?, ?, ?, ?) ON CONFLICT (character_id, fashion_id) DO NOTHING
    """, (role_id, skin.fashion_id, skin.color_index, skin.color_id, skin.color_count)).rowcount == 1


def load_mount_skins(database, role_id):
    return [MountSkin(*row) for row in database.execute("""
        SELECT fashion_id, color_index, color_id, color_count FROM global_mount_skins
        WHERE character_id = ? ORDER BY fashion_id
    """, (role_id,))]
