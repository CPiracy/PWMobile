"""Select quest-earned companions independently of ordinary pet slots."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import positive_item_integer, spend_material
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.global_wire import blob, integer, scalar_fields

REQUEST_PACK = 12770
OPEN_SKILL_FIELD = 1965
SYNC_PACK = 11652
SELECT = 10365
SYNC = 11999
LEARN = 11276
LEARNED = 12923
SYNC_FORMATION = 10306
MOON_DEITY = 23
MOON_SHIFT = 25
SWINGING_STRIKE_II = 421
SKILL_BOOKS = {(MOON_SHIFT, 0): 11550, (SWINGING_STRIKE_II, 0): 12276}
SKILL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_eidolon_skills (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        guid TEXT NOT NULL,
        mission_id INTEGER NOT NULL,
        skill_id INTEGER NOT NULL,
        learn_type INTEGER NOT NULL,
        PRIMARY KEY (character_id, guid, mission_id, skill_id)
    )
"""
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_eidolon_selection (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles(character_id) ON DELETE CASCADE,
        guid TEXT NOT NULL,
        mission_id INTEGER NOT NULL
    )
"""


@dataclass(frozen=True)
class Companion:
    """Define a quest companion and its optional authored mutation level."""

    data_id: int
    mutant: bool = False
    variant_level: int | None = None


def parse(profile, missions):
    """Validate a map from unsigned decimal companion IDs to required quests.

    Args:
        profile: Nonempty JSON object keyed by canonical GUID strings.
        missions: Configured mission definitions indexed by ID.

    Returns:
        Mission and optional roster entries keyed by unsigned companion GUID.

    Raises:
        ValueError: If an ID or a quest reference is invalid.
    """
    if not isinstance(profile, dict) or not profile:
        raise ValueError("Expected a nonempty companion mission map")
    result = {}
    roster = {}
    for key, mission in profile.items():
        companion = None
        if isinstance(mission, dict):
            mutant = mission.get("mutant", False)
            variant_level = mission.get("variant_level")
            if (
                mission.keys() - {"mutant", "variant_level"} != {"mission_id", "data_id"}
                or type(mutant) is not bool
                or type(mission["data_id"]) is not int
                or not 0 <= mission["data_id"] < 2**31
            ):
                raise ValueError("Expected a mission ID and nonnegative Eidolon data ID")
            if "variant_level" in mission and (not mutant or not positive_item_integer(variant_level)):
                raise ValueError("Expected a positive Eidolon variant level for a mutant companion")
            companion = Companion(mission["data_id"], mutant, variant_level)
            mission = mission["mission_id"]
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or len(key) > 20
            or int(key) >= 2**64 - 1
            or type(mission) is not int
            or mission not in missions
        ):
            raise ValueError("Expected a valid companion GUID and a configured mission")
        result[int(key)] = mission
        if companion is not None:
            roster[int(key)] = companion
    if roster and len(roster) != len(result):
        raise ValueError("Supply data IDs for all companions or none")
    return result, roster


def fate_formation(deployed):
    """Encode the one authored formation read by the client's Fate screen.

    All three positions are present so a vacant entry clears any former
    companion. This snapshot does not enable formation editing or effects.

    Args:
        deployed: Eligible companion GUIDs by the one-based server position.

    Returns:
        The selected plan and its three positions as a formation snapshot.
    """
    plan = integer(1, 0) + b"".join(integer(2, deployed.get(index, 2**64 - 1)) for index in range(1, 4))
    return integer(1, 0) + blob(2, plan)


def pack(database, role_id, missions, roster, *, open_ui=False):
    """Build the parallel lists of earned slots and companions for one role.

    Args:
        database: World connection holding a snapshot or a write transaction.
        role_id: Owner of the companion list.
        missions: Required mission per companion GUID.
        roster: Companion records for the configured slots.
        open_ui: Whether the player explicitly requested the list.

    Returns:
        Encoded pack, or None when no unsolicited update is needed.
    """
    indices = bytearray()
    companions = bytearray()
    for slot, guid in enumerate(sorted(roster)):
        mission = missions[guid]
        if not mission_is_turned_in(database, role_id, mission):
            continue
        companion = roster[guid]
        entry = integer(1, guid) + integer(2, companion.data_id) + integer(6, 1)
        if companion.variant_level is not None:
            entry += integer(7, companion.variant_level)
        skills = database.execute(
            """
            SELECT skill_id FROM global_eidolon_skills
            WHERE character_id=? AND guid=? AND mission_id=? ORDER BY skill_id
        """,
            (role_id, str(guid), mission),
        )
        for (skill,) in skills:
            tag = 41 if skill == MOON_SHIFT and companion.data_id == MOON_DEITY else 42
            entry += blob(tag, integer(1, skill) + integer(2, 1))
        indices.extend(integer(2, slot))
        companions.extend(blob(3, entry))
    if companions or open_ui:
        return integer(1, len(roster)) + indices + companions + integer(4, int(open_ui))


def active_guid(database, role_id, missions):
    """Return the selected GUID only while the matching quest is complete.

    Args:
        database: World database connection.
        role_id: Current character.
        missions: Current GUID to mission mapping.

    Returns:
        The selected companion GUID or None.
    """
    row = database.execute(
        "SELECT guid, mission_id FROM global_eidolon_selection WHERE character_id = ?", (role_id,)
    ).fetchone()
    if row is None:
        return None
    guid, mission = int(row[0]), row[1]
    if missions.get(guid) == mission and mission_is_turned_in(database, role_id, mission):
        return guid


def selection(database, role_id, missions, payload=None):
    """Restore or select a companion whose quest this role has turned in.

    The caller holds a transaction. SQLite uses signed integers, so the saved
    GUID uses decimal text. Both IDs must still match after a profile change.

    Args:
        database: World connection.
        role_id: Current role.
        missions: Validated GUID to quest mapping.
        payload: Single GUID field, or None to restore the previous selection.

    Returns:
        Active GUID sync body, or None if no valid selection exists.
    """
    if payload is None:
        guid = active_guid(database, role_id, missions)
        return None if guid is None else integer(1, 0) + integer(2, guid)
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0}))
    except (ValueError, IndexError):
        return None
    if len(fields) != 1:
        return None
    guid = fields[0][1]
    mission = missions.get(guid)
    if mission is None or not mission_is_turned_in(database, role_id, mission):
        return None
    database.execute(
        """
        INSERT INTO global_eidolon_selection (character_id, guid, mission_id) VALUES (?, ?, ?)
        ON CONFLICT(character_id) DO UPDATE SET guid = excluded.guid, mission_id = excluded.mission_id
    """,
        (role_id, str(guid), mission),
    )
    return integer(1, 0) + integer(2, guid)


def learn(database, role_id, missions, roster, payload):
    """Teach a selected quest companion a supported core or general trait.

    Args:
        database: Connection in the caller's immediate transaction.
        role_id: Owner of the companion and book.
        missions: Configured companion GUID to quest mapping.
        roster: Species and mutation status by GUID.
        payload: Companion GUID, skill ID and learning type.

    Returns:
        Changed inventory slots and the learning result, or None on refusal.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (ValueError, IndexError):
        return None
    values = dict(fields)
    if len(fields) != 3 or values.keys() != {1, 2, 3}:
        return None
    guid, skill, kind = values[1], values[2], values[3]
    book = SKILL_BOOKS.get((skill, kind))
    companion = roster.get(guid)
    if book is None or companion is None or active_guid(database, role_id, missions) != guid:
        return None
    if skill == MOON_SHIFT and companion.data_id != MOON_DEITY:
        return None
    if skill == SWINGING_STRIKE_II and not companion.mutant:
        return None
    if not database.execute(
        "SELECT 1 FROM global_role_stats WHERE character_id=? AND level BETWEEN 100 AND 999", (role_id,)
    ).fetchone():
        return None
    owner = role_id, str(guid), missions[guid]
    if database.execute(
        """
        SELECT 1 FROM global_eidolon_skills WHERE character_id=? AND guid=? AND mission_id=? AND skill_id=?
    """,
        (*owner, skill),
    ).fetchone():
        return None
    slots = spend_material(database, role_id, book, 1)
    if slots is None:
        return None
    saved = database.execute(
        """
        INSERT INTO global_eidolon_skills (character_id, guid, mission_id, skill_id, learn_type)
        VALUES (?, ?, ?, ?, ?)
    """,
        (*owner, skill, kind),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Eidolon skill was not saved")
    return slots, integer(1, guid) + integer(2, skill) + integer(3, kind)
