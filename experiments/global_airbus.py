"""Board configured AirBus routes in the local Global game server."""

from dataclasses import dataclass

from global_missions import (
    COMPLETED, MAX_MISSION_ID, TURNED_IN, MissionArea, mission_is_turned_in, mission_stage, parse_area,
)
from global_wire import integer, real, scalar_fields


BEGIN_AIRBUS = 12343
AIRBUS_DATA = 11348
MAX_LINE_ID = 2**31 - 1


@dataclass(frozen=True)
class BoardingPoint:
    area: MissionArea
    create_mission: int | None
    remove_mission: int | None
    unlock_missions: frozenset[int]

    def available(self, database, role_id):
        return (
            (self.create_mission is None or mission_stage(database, role_id, self.create_mission) is not None)
            and (self.remove_mission is None
                 or mission_stage(database, role_id, self.remove_mission) not in (COMPLETED, TURNED_IN))
            and any(mission_is_turned_in(database, role_id, mission_id) for mission_id in self.unlock_missions)
        )


def parse_airbus(config, scenes, missions):
    if config is None:
        return {}
    if not isinstance(config, list) or not config:
        raise ValueError("An AirBus profile requires a nonempty list of boarding points")
    routes = {}
    fields = {"line_id", "scene_class", "position", "radius", "create_mission", "remove_mission", "unlock_missions"}
    for row in config:
        if not isinstance(row, dict) or row.keys() != fields:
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
        if any(
            type(mission_id) is not int or not 1 <= mission_id <= MAX_MISSION_ID
            for mission_id in unlock + gates
        ):
            raise ValueError("Invalid AirBus mission IDs")
        if (create is not None and create not in missions) or not any(mission_id in missions for mission_id in unlock):
            raise ValueError("AirBus boarding requires its creation mission and at least one configured unlock mission")
        point = BoardingPoint(parse_area(row["position"], row["radius"]), create, remove, frozenset(unlock))
        routes.setdefault((scene, line), []).append(point)
    return routes


def boarding_line(payload):
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 5, 3: 5, 4: 5, 5: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    line = values.pop(1, None)
    zero = b"\x00" * 4
    if (len(fields) == 5 and line is not None and 0 <= line <= MAX_LINE_ID
            and values == {2: zero, 3: zero, 4: zero, 5: 0}):
        return line
    return None


def boarding_message(role_id, line_id, position):
    return (integer(1, role_id) + integer(2, 1) + integer(3, line_id) + integer(4, 0)
            + b"".join(real(tag, value) for tag, value in enumerate(position, 5)))
