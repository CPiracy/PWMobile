"""Author-owned flight rules for the local TCP practice scene."""

from dataclasses import dataclass
from math import dist, isfinite
import struct

from global_inventory import positive_item_integer
from global_wire import integer, real, scalar_fields


TAKEOFF = 10285
LAND = 10944
FLIGHT_DATA = 10721
FLIGHT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_flights (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        aircraft_id INTEGER NOT NULL
    )
"""


@dataclass(frozen=True)
class PracticeFlight:
    aircraft_id: int
    profession: int

    @classmethod
    def parse(cls, profile):
        if (not isinstance(profile, dict) or profile.keys() != {"aircraft_id", "profession"}
                or not positive_item_integer(profile["aircraft_id"])
                or type(profile["profession"]) is not int or profile["profession"] < 0):
            raise ValueError("Practice flight requires an aircraft ID and eligible profession")
        return cls(**profile)


def flight_request(payload):
    """Read the three confirmed coordinates and selected aircraft ID."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 5, 2: 5, 3: 5, 4: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) != 4 or values.keys() != {1, 2, 3, 4} or not positive_item_integer(values[4]):
        return None
    position = tuple(struct.unpack("<f", values[tag])[0] for tag in (1, 2, 3))
    if all(isfinite(coordinate) and abs(coordinate) <= 1e7 for coordinate in position):
        return values[4], position


def flight_data(role_id, flying, position, aircraft):
    return (integer(1, role_id) + integer(2, flying)
            + b"".join(real(tag, value) for tag, value in enumerate(position, 3)) + integer(6, aircraft))


def flight_state(database, role_id):
    return database.execute("""
        SELECT scene_class, aircraft_id FROM global_practice_flights WHERE character_id = ?
    """, (role_id,)).fetchone()


def practice_surface(ground, position):
    """Resolve a single unconditional surface in the authored flight area."""
    x, _, z = position
    heights = set(ground.surfaces_at(x, z))
    if len(heights) != 1:
        return None
    height, = heights
    try:
        return ground.resolve_entry((x, height, z))
    except ValueError:
        return None


def practice_air_position(ground, position):
    """Check clearance in a cell with one unambiguous ground surface.

    The client reaches the surface before sending its final landing request.
    Keep the flight mode valid there until the request commits the transition.

    Args:
        ground: Surface geometry for the practice scene.
        position: Candidate coordinates in world units.

    Returns:
        True when the position lies on or up to six units above the surface.
    """
    surface = practice_surface(ground, position)
    return surface is not None and 0 <= position[1] - surface[1] <= 6


def practice_air_move(ground, start, end):
    if dist(start, end) > 2:
        return False
    return all(practice_air_position(ground, tuple(a + (b - a) * step / 8 for a, b in zip(start, end)))
               for step in range(1, 9))
