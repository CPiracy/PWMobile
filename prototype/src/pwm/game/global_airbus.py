"""Board and finish configured AirBus routes in the local Global game server."""

from dataclasses import dataclass
from math import copysign

from pwm.game.global_missions import (
    COMPLETED,
    MAX_MISSION_ID,
    TURNED_IN,
    MissionArea,
    mission_is_turned_in,
    mission_stage,
    parse_area,
)
from pwm.protocol.catalog import command_type, single_values

BEGIN_AIRBUS = 12343
AIRBUS_DATA = 11348
REQUEST_SEAMLESS_SCENE = 13018
SERVER_SEAMLESS_FIELD = 10
AIRBUS_LINE_FIELD = 71
AIRBUS_INDEX_FIELD = 72
MAX_LINE_ID = 2**31 - 1


@dataclass(frozen=True)
class AirBusArrival:
    """Define the checked endpoint and completion limits for one authored ride."""

    area: MissionArea
    last_index: int
    min_travel_ms: int


@dataclass(frozen=True)
class AirBusTransfer:
    """Define one permitted boundary with checkpoints in both scene coordinate systems."""

    scene_class: int
    source: MissionArea
    destination: MissionArea
    next_index: int
    min_travel_ms: int


@dataclass
class AirBusRide:
    """Track the active socket's line, progress, and pending boundary confirmation."""

    line_id: int
    arrival: AirBusArrival | None
    departed_at_ms: int
    transfer: AirBusTransfer | None
    next_index: int = 0
    transfer_requested: bool = False
    transfer_reached: bool = False
    early_ack: bytes | None = None


@dataclass(frozen=True)
class BoardingPoint:
    area: MissionArea
    create_mission: int | None
    remove_mission: int | None
    unlock_missions: frozenset[int]
    arrival: AirBusArrival | None = None
    transfer: AirBusTransfer | None = None

    def available(self, database, role_id):
        return (
            (self.create_mission is None or mission_stage(database, role_id, self.create_mission) is not None)
            and (
                self.remove_mission is None
                or mission_stage(database, role_id, self.remove_mission) not in (COMPLETED, TURNED_IN)
            )
            and any(mission_is_turned_in(database, role_id, mission_id) for mission_id in self.unlock_missions)
        )


def parse_airbus(config, scenes, missions, *, admission_scenes=()):
    """Read boarding gates, endpoints and an optional single authored boundary.

    The endpoint must be suitable for saving in the final scene. A boundary
    leads to a registered scene without separate admission requirements.

    Legacy entries supply only the boarding rule.

    Args:
        config: Optional list of authored boarding entries.
        scenes: Available scene profiles keyed by class.
        missions: Configured mission definitions keyed by ID.
        admission_scenes: Destination classes reached through a separate admission flow.

    Returns:
        Boarding points grouped by scene class and line ID.

    Raises:
        ValueError: A boarding gate, arrival rule or scene reference is invalid.
    """
    if config is None:
        return {}
    if not isinstance(config, list) or not config:
        raise ValueError("An AirBus profile requires a nonempty list of boarding points")
    routes = {}
    fields = {"line_id", "scene_class", "position", "radius", "create_mission", "remove_mission", "unlock_missions"}
    for row in config:
        if not isinstance(row, dict) or row.keys() - {"arrival", "transfer"} != fields:
            raise ValueError("Invalid AirBus boarding point fields")
        line, scene = row["line_id"], row["scene_class"]
        if type(line) is not int or not 0 <= line <= MAX_LINE_ID:
            raise ValueError("Invalid AirBus line ID")
        if type(scene) is not int or scene not in scenes:
            raise ValueError("AirBus boarding scene is missing from the game profiles")
        create, remove, unlock = row["create_mission"], row["remove_mission"], row["unlock_missions"]
        if not isinstance(unlock, list) or not unlock:
            raise ValueError("AirBus boarding requires unlock missions")
        gates = [mission_id for mission_id in (create, remove) if mission_id is not None]
        if any(type(mission_id) is not int or not 1 <= mission_id <= MAX_MISSION_ID for mission_id in unlock + gates):
            raise ValueError("Invalid AirBus mission IDs")
        if (create is not None and create not in missions) or not any(mission_id in missions for mission_id in unlock):
            raise ValueError("AirBus boarding requires its creation mission and at least one configured unlock mission")
        transfer = None
        if "transfer" in row:
            transfer = parse_airbus_transfer(row["transfer"], scene, scenes, admission_scenes)
        arrival = None
        if "arrival" in row:
            settings = row["arrival"]
            if (
                not isinstance(settings, dict)
                or settings.keys() != {"position", "radius", "last_index", "min_travel_ms"}
                or not all(
                    type(settings[key]) is int and 0 < settings[key] <= MAX_LINE_ID
                    for key in ("last_index", "min_travel_ms")
                )
            ):
                raise ValueError("An AirBus arrival requires an endpoint, a last index and a minimum duration")
            area = parse_area(settings["position"], settings["radius"])
            profile = scenes[transfer.scene_class if transfer is not None else scene]
            if not profile.accepts_saved_position(area.position, profile.ground_profile):
                raise ValueError("An AirBus arrival requires a saved position in the final scene")
            arrival = AirBusArrival(area, settings["last_index"], settings["min_travel_ms"])
        if transfer is not None and (
            arrival is None
            or transfer.next_index >= arrival.last_index
            or transfer.min_travel_ms > arrival.min_travel_ms
        ):
            raise ValueError("An AirBus transfer must precede a configured arrival")
        point = BoardingPoint(
            parse_area(row["position"], row["radius"]), create, remove, frozenset(unlock), arrival, transfer
        )
        routes.setdefault((scene, line), []).append(point)
    return routes


def parse_airbus_transfer(settings, source_scene, scenes, admission_scenes):
    """Validate a directed route node and its authoritative destination location.

    Args:
        settings: Authored checkpoint, destination and minimum travel time.
        source_scene: Class of the boarding scene.
        scenes: Available scene profiles keyed by class.
        admission_scenes: Scene classes requiring separate admission.

    Returns:
        A boundary joining the specified scenes.

    Raises:
        ValueError: The boundary or its destination is invalid.
    """
    fields = {"scene_class", "position", "checkpoint_position", "radius", "next_index", "min_travel_ms"}
    if (
        not isinstance(settings, dict)
        or settings.keys() != fields
        or not all(
            type(settings[key]) is int and 0 < settings[key] <= MAX_LINE_ID
            for key in ("scene_class", "next_index", "min_travel_ms")
        )
    ):
        raise ValueError("An AirBus transfer requires a destination and one timed checkpoint")
    scene_class = settings["scene_class"]
    profile = scenes.get(scene_class)
    if (
        profile is None
        or scene_class == source_scene
        or scene_class in admission_scenes
        or profile.exit_to is not None
        or profile.copy_deadline is not None
    ):
        raise ValueError("An AirBus transfer requires a different scene without a separate admission")
    source = parse_area(settings["checkpoint_position"], settings["radius"])
    destination = parse_area(settings["position"], settings["radius"])
    if not profile.accepts_saved_position(destination.position, profile.ground_profile):
        raise ValueError("An AirBus transfer requires a saved position in the destination scene")
    return AirBusTransfer(scene_class, source, destination, settings["next_index"], settings["min_travel_ms"])


def requested_seamless_scene(payload, *, decoded=None):
    """Read the scene ID from the ordinary client-initiated boundary request.

    Args:
        payload: Encoded request containing only the destination class.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested class, or None for malformed or unsupported operations.
    """
    fields = single_values(REQUEST_SEAMLESS_SCENE, payload, decoded=decoded)
    if fields and fields.keys() == {1} and 0 < fields[1] <= MAX_LINE_ID:
        return fields[1]
    return None


def airbus_fields(payload, *, decoded=None):
    """Read all five request fields, rejecting extra, missing or duplicate tags.

    Args:
        payload: Encoded AirBus request.
        decoded: Optional request model from the dispatcher.

    Returns:
        Signed line and index with three position coordinates, or None.
    """
    fields = single_values(BEGIN_AIRBUS, payload, decoded=decoded)
    return fields if fields and fields.keys() == {1, 2, 3, 4, 5} else None


def boarding_line(payload, *, decoded=None):
    """Read the line of a boarding request with zero position and index.

    Args:
        payload: Encoded request received before boarding.
        decoded: Optional request model from the dispatcher.

    Returns:
        Configurable line ID, or None for any other request.
    """
    if (values := airbus_fields(payload, decoded=decoded)) is not None:
        zero = all(values[i] == 0 and copysign(1, values[i]) == 1 for i in (2, 3, 4))
        if zero and values[5] == 0 and 0 <= values[1] <= MAX_LINE_ID:
            return values[1]
    return None


def airbus_progress(payload, *, decoded=None):
    """Read a position report or the native signed terminal pair.

    Args:
        payload: Encoded request received during a ride.
        decoded: Optional request model from the dispatcher.

    Returns:
        Line, next path index and finite position, or None for invalid input.
    """
    if (values := airbus_fields(payload, decoded=decoded)) is None:
        return None
    line, index = values[1], values[5]
    if not (line == index == -1 or 0 <= line <= MAX_LINE_ID and 0 <= index <= MAX_LINE_ID):
        return None
    position = values[2], values[3], values[4]
    if all(-1e7 <= value <= 1e7 for value in position):
        return line, index, position
    return None


def airbus_message(role_id, line_id, position):
    """Encode the boarding or terminal AirBus state of a role.

    Args:
        role_id: Current role's network identifier.
        line_id: Boarding line identifier, or minus one for completion.
        position: Committed position of the role.

    Returns:
        The outgoing AirBus state body.
    """
    active = line_id >= 0
    x, y, z = position
    return command_type(AIRBUS_DATA)(
        f1=role_id, f2=active, f3=line_id, f4=0 if active else -1, f5=x, f6=y, f7=z
    ).SerializeToString()
