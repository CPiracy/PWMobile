"""Authored mission profiles for the local Global game server."""

from dataclasses import dataclass
from math import dist

from global_inventory import positive_item_integer
from global_shop import MAX_BALANCE
from global_wire import blob, integer, scalar_fields


MISSION_ACCEPT = 11257
MISSION_ACCEPT_RESULT = 10482
MISSION_STATE = 11827
MISSION_STATE_REQUEST = 12040
MISSION_SPECIAL_OPERATE = 11385
MISSION_COMMIT = 12895
MISSION_COMMIT_RESULT = 12550
MISSION_LIST = 11306
MISSION_PARAM = 11525
ACCEPTED = 1
COMPLETED = 2
TURNED_IN = 3
WAIT_ENTER_COPY_SCENE = 3
DONE_FLAG_WORDS = 256
MAX_MISSION_ID = 32 * DONE_FLAG_WORDS - 1
MAX_EXPERIENCE = 2**63 - 1
MISSION_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_missions (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        mission_id INTEGER NOT NULL CHECK (mission_id BETWEEN 1 AND 8191),
        stage INTEGER NOT NULL CHECK (stage BETWEEN 1 AND 3),
        loot_count INTEGER NOT NULL DEFAULT 0 CHECK (loot_count BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, mission_id)
    )
"""


@dataclass(frozen=True)
class MissionArea:
    position: tuple[float, float, float]
    radius: float

    def contains(self, point, *, inclusive=True):
        distance = dist(self.position, point)
        return distance <= self.radius if inclusive else distance < self.radius


def parse_area(position, radius):
    if not isinstance(position, list) or len(position) != 3 or not all(
        type(value) in (int, float) and -1e7 <= value <= 1e7 for value in position
    ):
        raise ValueError("Invalid mission position")
    if type(radius) not in (int, float) or not 0 < radius <= 1e7:
        raise ValueError("Invalid mission radius")
    return MissionArea(tuple(position), radius)


def mission_stage(database, role_id, mission_id):
    row = database.execute("""
        SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?
    """, (role_id, mission_id)).fetchone()
    return row[0] if row is not None else None


def mission_is_turned_in(database, role_id, mission_id):
    return mission_stage(database, role_id, mission_id) == TURNED_IN


def requested_mission_id(payload):
    """Read the single mission ID shared by accept, commit and special operate."""
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (IndexError, ValueError):
        return None
    if len(fields) == 1 and positive_item_integer(fields[0][1]):
        return fields[0][1]
    return None


def interaction_mission_id(payload):
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if (len(fields) == 3 and values.keys() == {1, 2, 3}
            and 1 <= values[1] <= MAX_MISSION_ID and values[2] == 0 and values[3] == COMPLETED):
        return values[1]
    return None


@dataclass(frozen=True)
class MissionNpc:
    data_id: int
    scene_class: int
    area: MissionArea


def parse_mission_npc(config, scene_class):
    if not isinstance(config, dict) or config.keys() - {"scene_class"} != {"data_id", "position", "radius"}:
        raise ValueError("A mission NPC requires data_id, position and radius")
    npc_scene = config.get("scene_class", scene_class)
    if not positive_item_integer(config["data_id"]) or not positive_item_integer(npc_scene):
        raise ValueError("Invalid mission NPC data ID or scene class")
    return MissionNpc(config["data_id"], npc_scene, parse_area(config["position"], config["radius"]))


@dataclass(frozen=True)
class MissionLoot:
    npc_data_id: int
    count: int
    per_defeat: int


@dataclass(frozen=True)
class MissionCopyScene:
    scene_class: int
    min_level: int
    profession: int
    excluded_missions: tuple[int, ...]
    defeat_targets: tuple[int, ...] = ()

    def admits(self, database, role):
        return (role["level"] >= self.min_level and role["profession"] == self.profession
                and not any(mission_stage(database, role["id"], mission_id) is not None
                            for mission_id in self.excluded_missions))


@dataclass(frozen=True)
class MissionProfile:
    scene_class: int
    mission_id: int
    npc: MissionNpc | None
    turn_in_npc: MissionNpc
    action: MissionArea | None
    experience: int
    prerequisite_id: int | None
    items: tuple[tuple[int, int], ...] = ()
    requires_interaction: bool = False
    silver: int = 0
    loot: MissionLoot | None = None
    copy_scene: MissionCopyScene | None = None
    complete_on_accept: bool = False
    auto_accept_next: int | None = None
    start_professions: tuple[int, ...] = ()

    def entry(self, state, loot_count=0, *, scene_class=None):
        if self.copy_scene is not None and state == ACCEPTED and self.copy_scene.scene_class != scene_class:
            state = WAIT_ENTER_COPY_SCENE
        active = blob(3, integer(1, state) + integer(2, loot_count) + integer(2, 0) * 4)
        unused = blob(3, integer(1, 0) + integer(2, 0) * 5)
        return integer(1, self.mission_id) + integer(2, 1) + active + unused * 2

    def prerequisite_met(self, database, role_id):
        return self.prerequisite_id is None or mission_is_turned_in(database, role_id, self.prerequisite_id)

    def accept(self, database, role_id):
        if not self.prerequisite_met(database, role_id):
            return False
        stage = COMPLETED if self.complete_on_accept else ACCEPTED
        return database.execute("""
            INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, ?)
            ON CONFLICT (character_id, mission_id) DO NOTHING
        """, (role_id, self.mission_id, stage)).rowcount == 1

    def advance(self, database, role_id, previous, stage):
        return database.execute("""
            UPDATE global_missions SET stage = ?
            WHERE character_id = ? AND mission_id = ? AND stage = ?
        """, (stage, role_id, self.mission_id, previous)).rowcount == 1

    def credit_defeat(self, database, role_id):
        return database.execute("""
            UPDATE global_missions
            SET loot_count = min(loot_count + :award, :total),
                stage = CASE WHEN loot_count + :award >= :total THEN :completed ELSE stage END
            WHERE character_id = :role_id AND mission_id = :mission_id AND stage = :accepted
            RETURNING loot_count, stage
        """, {"award": self.loot.per_defeat, "total": self.loot.count, "completed": COMPLETED,
              "role_id": role_id, "mission_id": self.mission_id, "accepted": ACCEPTED}).fetchone()


def initialize_missions(database):
    database.execute(MISSION_SCHEMA)
    if "loot_count" not in {row[1] for row in database.execute("PRAGMA table_info(global_missions)")}:
        database.execute("""
            ALTER TABLE global_missions ADD COLUMN loot_count INTEGER NOT NULL DEFAULT 0
            CHECK (loot_count BETWEEN 0 AND 2147483647)
        """)


def mission_snapshot(database, missions, role_id, *, scene_class=None):
    done_flags = [0] * DONE_FLAG_WORDS
    active = []
    for mission_id, stage, loot_count in database.execute("""
        SELECT mission_id, stage, loot_count FROM global_missions WHERE character_id = ? ORDER BY mission_id
    """, (role_id,)):
        mission = missions.get(mission_id)
        if mission is None:
            continue
        if stage == TURNED_IN:
            word, bit = divmod(mission_id, 32)
            done_flags[word] |= 1 << bit
        else:
            active.append(blob(1, mission.entry(stage, loot_count, scene_class=scene_class)))
    return b"".join(active) + b"".join(integer(2, word) for word in done_flags)


def parse_missions(profile):
    if profile is None:
        return {}
    entries = profile if isinstance(profile, list) else [profile]
    if not entries:
        raise ValueError("A mission chain requires at least one mission")
    missions = {}
    prerequisite_id = None
    for entry in entries:
        mission = parse_mission(entry, prerequisite_id)
        if mission.mission_id in missions:
            raise ValueError("Duplicate mission ID")
        if mission.prerequisite_id is not None and mission.prerequisite_id not in missions:
            raise ValueError("A mission prerequisite must refer to an earlier mission")
        missions[mission.mission_id] = mission
        prerequisite_id = mission.mission_id
    for mission in missions.values():
        if mission.auto_accept_next is not None:
            target = missions.get(mission.auto_accept_next)
            if target is None or target.prerequisite_id != mission.mission_id or target.copy_scene is not None:
                raise ValueError("An automatic follow-up must be a later mission requiring its predecessor")
        if mission.npc is None and not mission.start_professions:
            previous = missions.get(mission.prerequisite_id)
            if previous is None or previous.auto_accept_next != mission.mission_id:
                raise ValueError("A mission without an acceptance NPC requires an automatic predecessor")
    return missions


def parse_mission(profile, previous_mission_id):
    optional = {"experience", "items", "turn_in_npc", "silver", "prerequisite_id", "auto_accept_next",
                "start_professions"}
    if not isinstance(profile, dict) or profile.keys() - optional != {"scene_class", "mission_id", "npc", "action"}:
        raise ValueError("A mission requires scene_class, mission_id, npc and action")
    scene_class, mission_id = profile["scene_class"], profile["mission_id"]
    prerequisite_id = profile.get("prerequisite_id", previous_mission_id)
    if prerequisite_id is not None and (
        type(prerequisite_id) is not int or not 1 <= prerequisite_id <= MAX_MISSION_ID
    ):
        raise ValueError("Invalid mission prerequisite ID")
    action = profile["action"]
    experience = profile.get("experience", 0)
    silver = profile.get("silver", 0)
    if type(scene_class) is not int or not 0 < scene_class < 2**31:
        raise ValueError("Invalid mission scene class")
    if type(mission_id) is not int or not 1 <= mission_id <= MAX_MISSION_ID:
        raise ValueError("Invalid mission ID")
    auto_accept_next = profile.get("auto_accept_next")
    if auto_accept_next is not None and (
        type(auto_accept_next) is not int or not 1 <= auto_accept_next <= MAX_MISSION_ID
    ):
        raise ValueError("Invalid automatic follow-up ID")
    npc = parse_mission_npc(profile["npc"], scene_class) if profile["npc"] is not None else None
    start_professions = profile.get("start_professions", [])
    if (not isinstance(start_professions, list) or not all(map(positive_item_integer, start_professions))
            or len(start_professions) != len(set(start_professions))
            or (start_professions and (npc is not None or prerequisite_id is not None))):
        raise ValueError("An automatic starting mission requires unique professions and no acceptance NPC or prerequisite")
    turn_in_npc = parse_mission_npc(profile["turn_in_npc"], scene_class) if "turn_in_npc" in profile else npc
    if turn_in_npc is None:
        raise ValueError("A mission requires a turn-in NPC")
    if not isinstance(action, dict):
        raise ValueError("Expected a mission action object")
    loot = None
    area = None
    requires_interaction = False
    copy_scene = None
    complete_on_accept = False
    if action.keys() == {"loot"}:
        values = action["loot"]
        if (not isinstance(values, dict) or values.keys() != {"npc_data_id", "count", "per_defeat"}
                or not all(map(positive_item_integer, values.values()))):
            raise ValueError("A mission loot objective requires positive npc_data_id, count and per_defeat")
        loot = MissionLoot(**values)
    elif action.keys() == {"copy_scene"}:
        values = action["copy_scene"]
        if (npc is None or not isinstance(values, dict) or values.keys() - {"defeat_targets"}
                != {"scene_class", "min_level", "profession", "excluded_missions"}):
            raise ValueError("A mission copy scene requires scene_class, min_level, profession and excluded_missions")
        destination, level, profession, excluded = (values[key] for key in
                                                    ("scene_class", "min_level", "profession", "excluded_missions"))
        if (not all(map(positive_item_integer, (destination, level, profession))) or destination == scene_class
                or not isinstance(excluded, list)
                or any(type(value) is not int or not 1 <= value <= MAX_MISSION_ID for value in excluded)
                or len(excluded) != len(set(excluded)) or {mission_id, prerequisite_id}.intersection(excluded)):
            raise ValueError("Invalid mission copy scene requirements")
        defeat_targets = values.get("defeat_targets", [])
        if (not isinstance(defeat_targets, list) or not all(map(positive_item_integer, defeat_targets))
                or len(defeat_targets) != len(set(defeat_targets))):
            raise ValueError("Invalid mission copy scene defeat targets")
        copy_scene = MissionCopyScene(destination, level, profession, tuple(excluded), tuple(defeat_targets))
    elif action.keys() == {"complete_on_accept"} and action["complete_on_accept"] is True:
        complete_on_accept = True
    else:
        if action.keys() - {"requires_interaction"} != {"position", "radius"}:
            raise ValueError("A mission action requires position and radius")
        area = parse_area(action["position"], action["radius"])
        requires_interaction = action.get("requires_interaction", False)
        if type(requires_interaction) is not bool:
            raise ValueError("Mission requires_interaction must be a boolean")
    if type(experience) is not int or not 0 <= experience <= MAX_EXPERIENCE:
        raise ValueError("Invalid mission experience award")
    if type(silver) is not int or not 0 <= silver <= MAX_BALANCE:
        raise ValueError("Invalid mission silver award")
    items = profile.get("items", [])
    if not isinstance(items, list) or not all(
        isinstance(item, dict) and item.keys() == {"item_id", "quantity"}
        and all(map(positive_item_integer, item.values())) for item in items
    ):
        raise ValueError("Mission items require positive item_id and quantity")
    return MissionProfile(scene_class, mission_id, npc, turn_in_npc, area, experience, prerequisite_id,
                          items=tuple((item["item_id"], item["quantity"]) for item in items),
                          requires_interaction=requires_interaction, silver=silver, loot=loot, copy_scene=copy_scene,
                          complete_on_accept=complete_on_accept, auto_accept_next=auto_accept_next,
                          start_professions=tuple(start_professions))
