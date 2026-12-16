"""Author-owned flight rules for the local TCP practice scene."""

import struct
from dataclasses import dataclass
from math import ceil, dist, isfinite
from sqlite3 import IntegrityError

from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.protocol.global_wire import integer, real, scalar_fields

TAKEOFF = 10285
LAND = 10944
FLIGHT_DATA = 10721
AIRCRAFT_MARK = 10033
AIRCRAFT_MARK_RESULT = 11332
CLAIM_FLIGHT_TUTORIAL_REWARD = 12926
SYNC_FLIGHT_TUTORIAL_REWARD = 10248
TOGGLE_FAST_FLIGHT = 11782
FAST_FLIGHT_RESULT = 10445
AIR_STEP_LIMIT = 2.0
FAST_AIR_STEP_LIMIT = 8.0
FLIGHT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_flights (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        aircraft_id INTEGER NOT NULL
    )
"""
FLIGHT_TUTORIAL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_flight_tutorial_claims (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE
    )
"""
FLIGHT_WARDROBE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_flight_wardrobe (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        fashion_base_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, fashion_base_id)
    )
"""


@dataclass(frozen=True)
class FlightTutorialReward:
    """Define the completed lesson and configured backpack item for a claim."""

    mission_id: int
    item_id: int
    fashion_base_id: int | None = None


@dataclass(frozen=True)
class PracticeFlight:
    aircraft_id: int
    profession: int
    fast_step_limit: float | None = None
    tutorial_reward: FlightTutorialReward | None = None

    @classmethod
    def parse(cls, profile):
        """Validate the aircraft, profession, and optional rules.

        Args:
            profile: Authored flight configuration for a practice scene.
        Returns:
            The practice flight rules for the scene.
        Raises:
            ValueError: The profile contains invalid or unsupported values.
        """
        required = {"aircraft_id", "profession"}
        if (
            not isinstance(profile, dict)
            or not required <= profile.keys() <= required | {"fast_step_limit", "tutorial_reward"}
            or not positive_item_integer(profile["aircraft_id"])
            or type(profile["profession"]) is not int
            or profile["profession"] < 0
        ):
            raise ValueError("Practice flight requires an aircraft ID and eligible profession")
        if "fast_step_limit" in profile:
            step = profile["fast_step_limit"]
            if type(step) not in (int, float) or not AIR_STEP_LIMIT < step <= FAST_AIR_STEP_LIMIT:
                raise ValueError("Fast flight step limit must be greater than 2 and at most 8")
        if "tutorial_reward" in profile:
            reward = profile["tutorial_reward"]
            required_reward = {"mission_id", "item_id"}
            if (
                not isinstance(reward, dict)
                or not required_reward <= reward.keys() <= required_reward | {"fashion_base_id"}
                or not all(map(positive_item_integer, reward.values()))
            ):
                raise ValueError(
                    "Flight tutorial requires a completed mission, reward item and optional FashionBase ID"
                )
            profile = profile | {"tutorial_reward": FlightTutorialReward(**reward)}
        return cls(**profile)


def flight_tutorial_claimed(database, role_id):
    """Read whether this character has already obtained its tutorial reward.

    Args:
        database: Open game database connection.
        role_id: Current character identifier.

    Returns:
        Whether the claim committed.
    """
    return (
        database.execute(
            "SELECT 1 FROM global_flight_tutorial_claims WHERE character_id = ?",
            (role_id,),
        ).fetchone()
        is not None
    )


def flight_reward_allows_aircraft(database, role_id, reward):
    """Check the current profile's tutorial prerequisite for selecting or flying.

    Args:
        database: Open game database connection.
        role_id: Current character identifier.
        reward: The tutorial reward configured for the chosen aircraft.

    Returns:
        Whether the required receipt or opted-in wardrobe ownership exists.
    """
    if reward.fashion_base_id is None:
        return flight_tutorial_claimed(database, role_id)
    return (
        database.execute(
            """
        SELECT 1 FROM global_flight_wardrobe WHERE character_id = ? AND fashion_base_id = ?
    """,
            (role_id, reward.fashion_base_id),
        ).fetchone()
        is not None
    )


def register_flight_fashion(database, role_id, fashion_base_id):
    """Insert one permanent aerogear appearance in the caller's item transaction.

    Args:
        database: Connection holding the inventory write transaction.
        role_id: Character using the reward.
        fashion_base_id: FashionBase entry granted by the authored item.

    Returns:
        Whether a new appearance was registered.
    """
    return (
        database.execute(
            """
        INSERT INTO global_flight_wardrobe (character_id, fashion_base_id) VALUES (?, ?)
        ON CONFLICT (character_id, fashion_base_id) DO NOTHING
    """,
            (role_id, fashion_base_id),
        ).rowcount
        == 1
    )


def load_flight_fashions(database, role_id):
    """Return durable aircraft appearances for the role's wardrobe snapshot.

    Args:
        database: Open game database connection.
        role_id: Current character identifier.

    Returns:
        Owned FashionBase IDs in stable order.
    """
    return tuple(
        row[0]
        for row in database.execute(
            """
        SELECT fashion_base_id FROM global_flight_wardrobe WHERE character_id = ? ORDER BY fashion_base_id
    """,
            (role_id,),
        )
    )


def save_flight_tutorial_reward(database, role_id, bag, reward):
    """Grant an eligible tutorial reward and save its receipt together.

    Args:
        database: Connection in the caller's game write transaction.
        role_id: Character whose training qualified for the reward.
        bag: Backpack profile defining the item and its capacity.
        reward: Tutorial reward configured for the current scene.

    Returns:
        Updated slots, or None if the reward was claimed or does not fit.

    Raises:
        IntegrityError: The receipt could not be written.
    """
    if flight_tutorial_claimed(database, role_id):
        return None
    slots = add_items(database, role_id, bag, reward.item_id, 1)
    if slots is None:
        return None
    if (
        database.execute(
            "INSERT INTO global_flight_tutorial_claims (character_id) VALUES (?)",
            (role_id,),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not save the flight tutorial claim")
    return slots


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


def aircraft_mark_request(payload):
    """Read the single aircraft ID sent by the wardrobe selection.

    Args:
        payload: Protobuf body carrying the requested aircraft ID.

    Returns:
        The requested positive ID, or None for a malformed request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) != 1 or not positive_item_integer(fields[0][1]):
        return None
    return fields[0][1]


def flight_data(role_id, flying, position, aircraft):
    """Encode a role's flight state for the scene.

    The client uses the signed aircraft ID to remove the aircraft and
    restore ground controls. Landing sends -1 while the role retains its
    selected aircraft for the next takeoff.

    Args:
        role_id: ID of the role whose flight state changed.
        flying: Whether the role is airborne.
        position: Current scene coordinates in X, Y, Z order.
        aircraft: ID of the aircraft selected for the role.

    Returns:
        The serialized 10721 flight state payload.
    """
    return (
        integer(1, role_id)
        + integer(2, flying)
        + b"".join(real(tag, value) for tag, value in enumerate(position, 3))
        + integer(6, aircraft if flying else -1)
    )


def fast_flight_request(payload):
    """Read the manual speed button's single operation field.

    Args:
        payload: Encoded request from the manual speed button.
    Returns:
        The requested enabled state, or None for an unsupported form.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if fields == [(1, 0)]:
        return False
    if fields == [(1, 1)]:
        return True
    return None


def flight_state(database, role_id):
    return database.execute(
        """
        SELECT scene_class, aircraft_id FROM global_practice_flights WHERE character_id = ?
    """,
        (role_id,),
    ).fetchone()


def practice_surface(ground, position):
    """Resolve a single unconditional surface in the authored flight area."""
    x, _, z = position
    heights = set(ground.surfaces_at(x, z))
    if len(heights) != 1:
        return None
    (height,) = heights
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


def practice_air_move(ground, start, end, *, step_limit=AIR_STEP_LIMIT):
    """Check a flight step's distance and sample its entire path.

    Args:
        ground: Surface geometry for the practice scene.
        start: Current world coordinates.
        end: Proposed world coordinates.
        step_limit: Maximum distance for the pilot's current flight mode.
    Returns:
        Whether the path satisfies the distance and surface checks.
    """
    distance = dist(start, end)
    if distance > step_limit:
        return False
    steps = max(8, ceil(distance * 4))
    return all(
        practice_air_position(ground, tuple(a + (b - a) * step / steps for a, b in zip(start, end)))
        for step in range(1, steps + 1)
    )
