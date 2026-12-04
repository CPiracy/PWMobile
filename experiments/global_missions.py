"""One authored mission profile for the local Global game server."""

from dataclasses import dataclass
from math import dist

from global_wire import blob, integer


MISSION_ACCEPT = 11257
MISSION_ACCEPT_RESULT = 10482
MISSION_STATE = 11827
MISSION_COMMIT = 12895
MISSION_COMMIT_RESULT = 12550
MISSION_LIST = 11306
ACCEPTED = 1
COMPLETED = 2
TURNED_IN = 3
DONE_FLAG_WORDS = 256
MAX_MISSION_ID = 32 * DONE_FLAG_WORDS - 1
MAX_EXPERIENCE = 2**63 - 1
MISSION_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_missions (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        mission_id INTEGER NOT NULL CHECK (mission_id BETWEEN 1 AND 8191),
        stage INTEGER NOT NULL CHECK (stage BETWEEN 1 AND 3),
        PRIMARY KEY (character_id, mission_id)
    )
"""


@dataclass(frozen=True)
class MissionArea:
    position: tuple[float, float, float]
    radius: float

    def contains(self, point):
        return dist(self.position, point) <= self.radius


def parse_area(position, radius):
    if not isinstance(position, list) or len(position) != 3 or not all(
        type(value) in (int, float) and -1e7 <= value <= 1e7 for value in position
    ):
        raise ValueError("Invalid mission position")
    if type(radius) not in (int, float) or not 0 < radius <= 1e7:
        raise ValueError("Invalid mission radius")
    return MissionArea(tuple(position), radius)


@dataclass(frozen=True)
class MissionProfile:
    scene_class: int
    mission_id: int
    npc_data_id: int
    npc: MissionArea
    action: MissionArea
    experience: int

    def entry(self, state):
        parameters = integer(2, 0) * 5
        active = blob(3, integer(1, state) + parameters)
        unused = blob(3, integer(1, 0) + parameters)
        return integer(1, self.mission_id) + integer(2, 1) + active + unused * 2

    def snapshot(self, database, role_id):
        row = database.execute("""
            SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?
        """, (role_id, self.mission_id)).fetchone()
        done_flags = [0] * DONE_FLAG_WORDS
        active = b""
        if row is not None and row[0] == TURNED_IN:
            word, bit = divmod(self.mission_id, 32)
            done_flags[word] = 1 << bit
        elif row is not None:
            active = blob(1, self.entry(row[0]))
        return active + b"".join(integer(2, word) for word in done_flags)

    def accept(self, database, role_id):
        return database.execute("""
            INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, ?)
            ON CONFLICT (character_id, mission_id) DO NOTHING
        """, (role_id, self.mission_id, ACCEPTED)).rowcount == 1

    def advance(self, database, role_id, previous, stage):
        return database.execute("""
            UPDATE global_missions SET stage = ?
            WHERE character_id = ? AND mission_id = ? AND stage = ?
        """, (stage, role_id, self.mission_id, previous)).rowcount == 1


def parse_mission(profile):
    if profile is None:
        return None
    if not isinstance(profile, dict) or profile.keys() - {"experience"} != {
        "scene_class", "mission_id", "npc", "action",
    }:
        raise ValueError("A mission requires scene_class, mission_id, npc and action")
    scene_class, mission_id = profile["scene_class"], profile["mission_id"]
    npc, action = profile["npc"], profile["action"]
    experience = profile.get("experience", 0)
    if type(scene_class) is not int or not 0 < scene_class < 2**31:
        raise ValueError("Invalid mission scene class")
    if type(mission_id) is not int or not 1 <= mission_id <= MAX_MISSION_ID:
        raise ValueError("Invalid mission ID")
    if not isinstance(npc, dict) or npc.keys() != {"data_id", "position", "radius"}:
        raise ValueError("A mission NPC requires data_id, position and radius")
    if not isinstance(action, dict) or action.keys() != {"position", "radius"}:
        raise ValueError("A mission action requires position and radius")
    if type(npc["data_id"]) is not int or not 0 < npc["data_id"] < 2**31:
        raise ValueError("Invalid mission NPC data ID")
    if type(experience) is not int or not 0 <= experience <= MAX_EXPERIENCE:
        raise ValueError("Invalid mission experience award")
    return MissionProfile(scene_class, mission_id, npc["data_id"],
                          parse_area(npc["position"], npc["radius"]), parse_area(**action), experience)
