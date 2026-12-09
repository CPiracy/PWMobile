"""Configured trait selection for the local game's equipment panel."""

from dataclasses import dataclass

from global_inventory import positive_item_integer
from global_wire import blob, integer, scalar_fields


STARPLATE_SLOT = 16
CHANGE_STARPLATE_TRAIT = 10309
SYNC_STARPLATE = 11980
ACTIVATE_TRAIT = 2
CANCEL_TRAIT = 3
TRAIT_CHANGED = 3
STARPLATE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_starplate_traits (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        star_id INTEGER NOT NULL CHECK (star_id > 0)
    )
"""


@dataclass(frozen=True)
class Starplate:
    """Keep authored stars and their shared activation threshold."""

    item_id: int
    min_star_level: int
    stars: dict[int, int]

    @classmethod
    def parse(cls, config, bag):
        """Validate an optional profile against the existing equipment rules.

        Args:
            config: JSON profile defining the eligible item and available stars.
            bag: Backpack profile with the corresponding equipment rule.
        Returns:
            The configured profile, or None when disabled.
        Raises:
            ValueError: A star, threshold, or equipment rule is invalid.
        """
        if config is None:
            return None
        if not isinstance(config, dict) or config.keys() != {"item_id", "min_star_level", "stars"}:
            raise ValueError("A Starplate profile requires an item, threshold and stars")
        item_id, min_level, stars = (config[key] for key in ("item_id", "min_star_level", "stars"))
        item = bag.equipment.get(item_id) if bag is not None and positive_item_integer(item_id) else None
        if item is None or item.slot != STARPLATE_SLOT or not positive_item_integer(min_level):
            raise ValueError("Starplate requires an eligible item for equipment slot 16 and a positive threshold")
        if not isinstance(stars, dict) or not stars or any(
            not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 10
            or not positive_item_integer(int(key)) or str(int(key)) != key or not positive_item_integer(level)
            for key, level in stars.items()
        ):
            raise ValueError("Starplate needs positive star IDs and levels")
        return cls(item_id, min_level, {int(key): level for key, level in stars.items()})

    def equipped(self, database, role_id):
        """Return whether the selected role is wearing the configured item."""
        return database.execute("""
            SELECT 1 FROM global_equipment WHERE character_id = ? AND slot = ? AND item_id = ?
        """, (role_id, STARPLATE_SLOT, self.item_id)).fetchone() is not None

    def selected(self, database, role_id):
        """Return the eligible saved selection or zero for an inactive trait."""
        result = database.execute("SELECT star_id FROM global_starplate_traits WHERE character_id = ?",
                                  (role_id,)).fetchone()
        return result[0] if result and self.stars.get(result[0], 0) >= self.min_star_level else 0

    def change_selection(self, database, role_id, payload):
        """Commit a valid activation or cancellation in the caller's transaction.

        An activation replaces only this character's active trait. A stale
        cancellation cannot clear the trait selected by a later command.

        Args:
            database: SQLite connection in the caller's write transaction.
            role_id: ID of the authenticated and selected character.
            payload: Encoded request containing a star, operation and parameter.
        Returns:
            The active star ID, zero after cancellation, or None on rejection.
        """
        try:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
        except (IndexError, ValueError):
            return None
        values = dict(fields)
        if len(fields) != 3 or values.keys() != {1, 2, 3} or values[3] != 0:
            return None
        star, operation = values[1], values[2]
        if (operation not in (ACTIVATE_TRAIT, CANCEL_TRAIT)
                or self.stars.get(star, 0) < self.min_star_level or not self.equipped(database, role_id)):
            return None
        active = self.selected(database, role_id)
        if operation == CANCEL_TRAIT:
            if active != star:
                return None
            removed = database.execute("DELETE FROM global_starplate_traits WHERE character_id = ?", (role_id,))
            return 0 if removed.rowcount == 1 else None
        if active == star:
            return active
        saved = database.execute("""
            INSERT INTO global_starplate_traits (character_id, star_id) VALUES (?, ?)
            ON CONFLICT (character_id) DO UPDATE SET star_id = excluded.star_id
        """, (role_id, star))
        return star if saved.rowcount == 1 else None

    def packet(self, profession, *, opened, active=0, sync_type=0):
        """Serialize the current configuration and selection for its owner.

        Args:
            profession: Class of the role receiving the snapshot.
            opened: Whether the profile's equipment condition is satisfied.
            active: Current star ID, or zero when no trait is active.
            sync_type: Initial snapshot or a trait selection update.
        Returns:
            The encoded Starplate snapshot.
        """
        stars = self.stars if opened else {}
        return b"".join(blob(1, integer(1, star) + integer(2, level) + integer(3, 0) + integer(4, 0))
                        for star, level in sorted(stars.items())) + (
            integer(2, int(opened)) + integer(3, 0) + integer(4, active)
            + integer(5, sync_type) + integer(6, profession) + integer(7, 0)
        )
