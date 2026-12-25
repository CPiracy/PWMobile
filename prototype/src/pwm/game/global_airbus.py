"""Board and finish configured AirBus routes in the local Global game server."""

import json
from dataclasses import dataclass
from hashlib import sha256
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
    """Define an ordered boundary with airborne checkpoints and a saved destination."""

    scene_class: int
    source: MissionArea
    destination: MissionArea
    resume: MissionArea
    next_index: int
    min_travel_ms: int


@dataclass(frozen=True)
class BoardingPoint:
    """Define the admission and itinerary for one boarding point."""

    area: MissionArea
    create_mission: int | None
    remove_mission: int | None
    unlock_missions: frozenset[int]
    arrival: AirBusArrival | None = None
    transfers: tuple[AirBusTransfer, ...] = ()
    resume_key: str | None = None

    def available(self, database, role_id):
        """Check the boarding mission gates in the caller's current snapshot."""
        return (
            (self.create_mission is None or mission_stage(database, role_id, self.create_mission) is not None)
            and (
                self.remove_mission is None
                or mission_stage(database, role_id, self.remove_mission) not in (COMPLETED, TURNED_IN)
            )
            and any(mission_is_turned_in(database, role_id, mission_id) for mission_id in self.unlock_missions)
        )


@dataclass
class AirBusRide:
    """Track the committed leg and the socket's pending boundary evidence."""

    line_id: int
    point: BoardingPoint
    departed_at_ms: int
    attempt: str | None = None
    leg: int = 0
    next_index: int = 0
    transfer_requested: bool = False
    transfer_reached: bool = False
    early_ack: bytes | None = None

    @property
    def arrival(self):
        """Return the configured terminal stop."""
        return self.point.arrival

    @property
    def transfer(self):
        """Return the next permitted boundary, if any."""
        return self.point.transfers[self.leg] if self.leg < len(self.point.transfers) else None

    @property
    def crossed(self):
        """Return the most recently committed boundary, if any."""
        return self.point.transfers[self.leg - 1] if self.leg else None


def parse_airbus(config, scenes, missions, *, admission_scenes=()):
    """Read boarding gates, endpoints and optional ordered boundaries.

    The endpoint must be suitable for saving in the final scene. A boundary
    leads to a registered scene without separate admission requirements.

    The list form opts into durable travel. Older profiles retain their
    boarding-only, same-scene or single-boundary behavior.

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
        if not isinstance(row, dict) or row.keys() - {"arrival", "transfer", "transfers"} != fields:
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
        resumable = "transfers" in row
        if resumable and (
            "transfer" in row
            or not isinstance(row["transfers"], list)
            or not row["transfers"]
            or not scenes[scene].supports_public_return
            or scene in admission_scenes
        ):
            raise ValueError("An AirBus itinerary requires a public boarding scene and one nonempty boundary list")
        area = parse_area(row["position"], row["radius"])
        if resumable and not scenes[scene].accepts_entry_position(area.position, scenes[scene].ground_profile):
            raise ValueError("An AirBus itinerary requires a restorable boarding position")
        transfers = []
        previous_scene = scene
        for settings in row.get("transfers", [row["transfer"]] if "transfer" in row else ()):
            transfer = parse_airbus_transfer(settings, previous_scene, scenes, admission_scenes, resumable=resumable)
            if transfers and (
                transfer.next_index <= transfers[-1].next_index or transfer.min_travel_ms < transfers[-1].min_travel_ms
            ):
                raise ValueError("AirBus boundary indexes and minimum travel times must be ordered")
            transfers.append(transfer)
            previous_scene = transfer.scene_class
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
            endpoint = parse_area(settings["position"], settings["radius"])
            profile = scenes[previous_scene]
            accepts = profile.accepts_entry_position if resumable else profile.accepts_saved_position
            if not accepts(endpoint.position, profile.ground_profile):
                raise ValueError("An AirBus arrival requires a saved position in the final scene")
            arrival = AirBusArrival(endpoint, settings["last_index"], settings["min_travel_ms"])
        if transfers and (
            arrival is None
            or transfers[-1].next_index >= arrival.last_index
            or transfers[-1].min_travel_ms > arrival.min_travel_ms
        ):
            raise ValueError("An AirBus transfer must precede a configured arrival")
        resume_key = sha256(json.dumps(row, sort_keys=True).encode()).hexdigest() if resumable else None
        point = BoardingPoint(area, create, remove, frozenset(unlock), arrival, tuple(transfers), resume_key)
        routes.setdefault((scene, line), []).append(point)
    return routes


def parse_airbus_transfer(settings, source_scene, scenes, admission_scenes, *, resumable=False):
    """Validate a directed route node and its authoritative destination location.

    Args:
        settings: Authored checkpoint, destination and minimum travel time.
        source_scene: Class of the boarding scene.
        scenes: Available scene profiles keyed by class.
        admission_scenes: Scene classes requiring separate admission.
        resumable: Whether this boundary will restore from a saved public position.

    Returns:
        A boundary joining the specified scenes.

    Raises:
        ValueError: The boundary or its destination is invalid.
    """
    fields = {"scene_class", "position", "checkpoint_position", "radius", "next_index", "min_travel_ms"}
    if (
        not isinstance(settings, dict)
        or settings.keys() - {"resume_position"} != fields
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
        or (resumable and not profile.supports_public_return)
    ):
        raise ValueError("An AirBus transfer requires a different scene without a separate admission")
    source = parse_area(settings["checkpoint_position"], settings["radius"])
    destination = parse_area(settings["position"], settings["radius"])
    accepts = profile.accepts_entry_position if resumable else profile.accepts_saved_position
    if not accepts(destination.position, profile.ground_profile):
        raise ValueError("An AirBus transfer requires a saved position in the destination scene")
    resume = parse_area(settings.get("resume_position", settings["position"]), settings["radius"])
    for boundary, scene in ((source, scenes[source_scene]), (resume, profile)):
        if (
            resumable
            and scene.ground is not None
            and scene.ground.cell_at(boundary.position[0], boundary.position[2]) is None
        ):
            raise ValueError("An AirBus checkpoint must be inside its scene grid")
    return AirBusTransfer(scene_class, source, destination, resume, settings["next_index"], settings["min_travel_ms"])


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
