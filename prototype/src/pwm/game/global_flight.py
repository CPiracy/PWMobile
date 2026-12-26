"""Author-owned flight rules for the local TCP practice scene."""

from dataclasses import dataclass
from math import ceil, dist, isfinite

from pwm.db import flight as store
from pwm.db.flight import FLIGHT_SCHEMA as FLIGHT_SCHEMA
from pwm.db.flight import FLIGHT_TUTORIAL_SCHEMA as FLIGHT_TUTORIAL_SCHEMA
from pwm.db.flight import FLIGHT_WARDROBE_SCHEMA as FLIGHT_WARDROBE_SCHEMA
from pwm.db.flight import flight_state as flight_state
from pwm.db.flight import flight_tutorial_claimed as flight_tutorial_claimed
from pwm.db.flight import load_flight_fashions as load_flight_fashions
from pwm.db.flight import register_flight_fashion as register_flight_fashion
from pwm.game.global_inventory import add_items, positive_item_integer
from pwm.protocol.catalog import command_type, single_values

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


@dataclass(frozen=True)
class FlightTutorialReward:
    """Define the completed lesson and configured backpack item for a claim."""

    mission_id: int
    item_id: int
    fashion_base_id: int | None = None


@dataclass(frozen=True)
class PracticeFlight:
    aircraft_id: int
    profession: int | None = None
    fast_step_limit: float | None = None
    tutorial_reward: FlightTutorialReward | None = None
    professions: tuple[int, ...] = ()
    highest_surface: bool = False

    def admits(self, profession):
        """Check whether the current profession can use the configured aircraft.

        Args:
            profession: Stored character profession.

        Returns:
            Whether the profession is listed in this flight profile.
        """
        return profession in (self.professions or (self.profession,))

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
        allowed = {"aircraft_id", "profession", "professions", "highest_surface", "fast_step_limit", "tutorial_reward"}
        if (
            not isinstance(profile, dict)
            or profile.keys() - allowed
            or not positive_item_integer(profile.get("aircraft_id"))
            or len(profile.keys() & {"profession", "professions"}) != 1
            or type(profile.get("highest_surface", False)) is not bool
        ):
            raise ValueError("Practice flight requires an aircraft ID and eligible professions")
        professions = profile.get("professions", [profile.get("profession")])
        if (
            not isinstance(professions, list)
            or not professions
            or any(type(value) is not int or not 0 <= value < 2**31 for value in professions)
            or len(set(professions)) != len(professions)
        ):
            raise ValueError("Practice flight professions must be distinct nonnegative integers")
        if "professions" in profile:
            profile = profile | {"professions": tuple(professions)}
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
    return store.owns(database, role_id, reward.fashion_base_id)


def save_flight_tutorial_reward(database, role_id, bag, reward, *, grant=add_items):
    """Grant an eligible tutorial reward and save its receipt together.

    Args:
        database: Connection in the caller's game write transaction.
        role_id: Character whose training qualified for the reward.
        bag: Backpack profile defining the item and its capacity.
        reward: Tutorial reward configured for the current scene.
        grant: Deliver the item and collect any mailbox notification.

    Returns:
        Updated slots, or None if the reward was claimed or does not fit.

    Raises:
        IntegrityError: The receipt could not be written.
    """
    if flight_tutorial_claimed(database, role_id):
        return None
    slots = grant(database, role_id, bag, reward.item_id, 1)
    if slots is None:
        return None
    store.claim(database, role_id)
    return slots


def flight_request(payload, *, command=TAKEOFF, decoded=None):
    """Read the three confirmed coordinates and selected aircraft ID."""
    values = single_values(command, payload, decoded=decoded)
    if not values or values.keys() != {1, 2, 3, 4} or not positive_item_integer(values[4]):
        return None
    position = values[1], values[2], values[3]
    if all(isfinite(coordinate) and abs(coordinate) <= 1e7 for coordinate in position):
        return values[4], position


def aircraft_mark_request(payload, *, decoded=None):
    """Read the single aircraft ID sent by the wardrobe selection.

    Args:
        payload: Protobuf body carrying the requested aircraft ID.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested positive ID, or None for a malformed request.
    """
    fields = single_values(AIRCRAFT_MARK, payload, decoded=decoded)
    if fields and fields.keys() == {1} and positive_item_integer(fields[1]):
        return fields[1]
    return None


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
    x, y, z = position
    return command_type(FLIGHT_DATA)(
        f1=role_id, f2=flying, f3=x, f4=y, f5=z, f6=aircraft if flying else -1
    ).SerializeToString()


def fast_flight_request(payload, *, decoded=None):
    """Read the manual speed button's single operation field.

    Args:
        payload: Encoded request from the manual speed button.
        decoded: Optional request model from the dispatcher.
    Returns:
        The requested enabled state, or None for an unsupported form.
    """
    fields = single_values(TOGGLE_FAST_FLIGHT, payload, decoded=decoded)
    if fields and fields.keys() == {1} and fields[1] in (0, 1):
        return bool(fields[1])
    return None


def practice_surface(ground, position, *, highest=False):
    """Resolve an unconditional surface for the authored flight area.

    Args:
        ground: POLE geometry for the active scene.
        position: Position providing the horizontal coordinates.
        highest: Whether a flight route explicitly uses the topmost surface.

    Returns:
        The validated surface or None where the chosen policy cannot resolve it.
    """
    x, _, z = position
    heights = ground.surfaces_at(x, z)
    if not heights or not highest and len(set(heights)) != 1:
        return None
    height = max(heights)
    try:
        return ground.resolve_entry((x, height, z))
    except ValueError:
        return None


def practice_air_position(ground, position, *, highest=False):
    """Check clearance in a cell with one unambiguous ground surface.

    The client reaches the surface before sending its final landing request.
    Keep the flight mode valid there until the request commits the transition.

    Args:
        ground: Surface geometry for the practice scene.
        position: Candidate coordinates in world units.
        highest: Whether flight is restricted to clearance above the topmost POLE surface.

    Returns:
        True when the position lies on or up to six units above the surface.
    """
    surface = practice_surface(ground, position, highest=highest)
    return surface is not None and 0 <= position[1] - surface[1] <= 6


def practice_air_move(ground, start, end, *, step_limit=AIR_STEP_LIMIT, highest=False):
    """Check a flight step's distance and sample its entire path.

    Args:
        ground: Surface geometry for the practice scene.
        start: Current world coordinates.
        end: Proposed world coordinates.
        step_limit: Maximum distance for the pilot's current flight mode.
        highest: Whether each sample must lie above the topmost POLE surface.
    Returns:
        Whether the path satisfies the distance and surface checks.
    """
    distance = dist(start, end)
    if distance > step_limit:
        return False
    steps = max(8, ceil(distance * 4))
    return all(
        practice_air_position(ground, tuple(a + (b - a) * step / steps for a, b in zip(start, end)), highest=highest)
        for step in range(1, steps + 1)
    )
