"""Expose the quest reward Mount Spirit in the client's Fairy collection."""

from sqlite3 import IntegrityError

from pwm.game.global_inventory import spend_material
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.global_wire import blob, integer, real, scalar_fields

OPEN_FAIRY = 247
ASK_PACK = 10086
SYNC_PACK = 10397
PACK_SIZE = 12828
SET_BATTLE = 11280
UPDATE_BATTLE = 11906
MIN_LEVEL = 30
GUID = 9308
LEARN = 10053
REPLACE = 10589
SKILL_REMOVER = 10019
REPLACEMENT_COST = 1
DEXTERITY = 1
BASH = 4
MAGIC_BURST = 5
SUPPORT = 7
SKILL_BOOKS = {DEXTERITY: 11003, BASH: 11006, MAGIC_BURST: 11007, SUPPORT: 11009}
BOOK_MIN_LEVEL = 35
BOOK_MAX_LEVEL = 999
DEXTERITY_AGI = 2
BASH_PATK = 37
SKILL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mount_spirit_skills (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        mission_id INTEGER NOT NULL,
        skill_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, mission_id)
    )
"""
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mount_spirit_fight (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        mission_id INTEGER NOT NULL
    )
"""


def is_deployed(database, role_id, mission_id):
    """Check whether the current mission reward is deployed for this role."""
    return (
        database.execute(
            """
        SELECT 1 FROM global_mount_spirit_fight WHERE character_id=? AND mission_id=?
    """,
            (role_id, mission_id),
        ).fetchone()
        is not None
    )


def learn(database, role_id, mission_id, payload, *, replace=False):
    """Spend one matching book for the first passive slot of an earned Mount Spirit.

    Args:
        database: World connection holding an immediate transaction.
        role_id: Current character.
        mission_id: Configured unlock quest.
        payload: Fairy GUID, skill ID and learning type or old and new skills.
        replace: Require an existing matching passive and a Skill Remover.

    Returns:
        Changed bag slots and the refreshed roster, or None on refusal.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (ValueError, IndexError):
        return None
    request = dict(fields)
    if set(request) != {1, 2, 3} or len(fields) != 3 or request[1] != GUID:
        return None
    old, skill = (request[2], request[3]) if replace else (None, request[2])
    if skill not in SKILL_BOOKS or old == skill or (not replace and request[3] != 0):
        return None
    if not database.execute(
        """
        SELECT 1 FROM global_role_stats WHERE character_id=? AND level BETWEEN ? AND ?
    """,
        (role_id, BOOK_MIN_LEVEL, BOOK_MAX_LEVEL),
    ).fetchone():
        return None
    if (
        not mission_is_turned_in(database, role_id, mission_id)
        or is_deployed(database, role_id, mission_id)
        or passive_skill(database, role_id, mission_id) != old
    ):
        return None
    slots = spend_material(database, role_id, SKILL_BOOKS[skill], 1)
    if slots is None:
        return None
    if replace:
        materials = spend_material(database, role_id, SKILL_REMOVER, REPLACEMENT_COST)
        if materials is None:
            raise IntegrityError("Missing Skill Remover after book debit")
        slots.update(materials)
        saved = database.execute(
            """
            UPDATE global_mount_spirit_skills SET skill_id=?
            WHERE character_id=? AND mission_id=? AND skill_id=?
        """,
            (skill, role_id, mission_id, old),
        )
    else:
        saved = database.execute(
            """
            INSERT INTO global_mount_spirit_skills (character_id, mission_id, skill_id) VALUES (?, ?, ?)
        """,
            (role_id, mission_id, skill),
        )
    if saved.rowcount != 1:
        raise IntegrityError("Mount Spirit skill was not saved")
    return slots, integer(1, 0) + blob(2, mount_spirit(skill)) + integer(3, 0)


def passive_skill(database, role_id, mission_id):
    """Read the passive slot for this character and quest reward."""
    row = database.execute(
        """
        SELECT skill_id FROM global_mount_spirit_skills WHERE character_id=? AND mission_id=?
    """,
        (role_id, mission_id),
    ).fetchone()
    return row[0] if row else None


def mount_spirit(skill=None):
    """Encode the level-one reward with three core and eight passive skill slots.

    The client reads every slot and the evolution record even for a newly
    acquired companion with no passive skills or evolution progress.

    Args:
        skill: Optional first passive skill at level one.

    Returns:
        One Fairy record with Attack and the observed starting attributes.
    """
    identity = (
        integer(1, GUID)
        + integer(2, 8)
        + integer(3, 8)
        + blob(4, b"Mount Spirit")
        + integer(5, 0)
        + integer(6, 1)
        + integer(7, 0)
        + real(8, 0.871)
    )
    aptitudes = integer(9, 1479) + integer(10, 1465) + integer(11, 992) + integer(12, 1475)
    core = integer(18, 1007) + integer(18, -1) * 2 + integer(19, 1) + integer(19, 0) * 2
    level = int(skill is not None)
    passive = integer(20, skill or -1) + integer(20, -1) * 7 + integer(21, level) + integer(21, 0) * 7
    attack = 24 + (BASH_PATK if skill == BASH else 0)
    stats = integer(26, 48) + integer(36, attack)
    if skill == MAGIC_BURST:
        stats += integer(37, 37)
    stats += integer(38, 2000)
    if skill == SUPPORT:
        stats += integer(39, 37)
    if skill == DEXTERITY:
        stats += integer(46, DEXTERITY_AGI)
    real_levels = integer(62, level) + integer(62, 0) * 7
    return identity + aptitudes + core + passive + stats + real_levels + integer(76, -1) + blob(81, b"")


def packets(database, role_id, mission_id, message=None, payload=b""):
    """Build collection or selection updates within the caller's transaction.

    Quest completion is the ownership record. Recall clears the Fight choice
    without releasing the pet or forgetting its skills.

    Args:
        database: World connection.
        role_id: Current character.
        mission_id: Configured unlock quest.
        message: Collection request, selection request or None for a refresh.
        payload: Decoded request body.

    Returns:
        Ordered packet pairs to send after commit, empty for an invalid request.
    """
    owned = mission_is_turned_in(database, role_id, mission_id)
    if message == SET_BATTLE:
        if not owned or payload not in (integer(1, GUID), integer(1, -1)):
            return ()
        active = payload == integer(1, GUID)
        if active:
            database.execute(
                """
                INSERT INTO global_mount_spirit_fight (character_id, mission_id) VALUES (?, ?)
                ON CONFLICT(character_id) DO UPDATE SET mission_id=excluded.mission_id
            """,
                (role_id, mission_id),
            )
        else:
            database.execute("DELETE FROM global_mount_spirit_fight WHERE character_id=?", (role_id,))
    else:
        if payload:
            return ()
        active = owned and is_deployed(database, role_id, mission_id)
    status = integer(1, GUID if active else -1) + real(2, float(active)) + integer(3, int(active)) + integer(4, 0)
    if message == SET_BATTLE:
        return ((UPDATE_BATTLE, status),)
    roster = b""
    if owned:
        roster = integer(1, 0) + blob(2, mount_spirit(passive_skill(database, role_id, mission_id)))
    return ((PACK_SIZE, integer(1, 4)), (SYNC_PACK, roster + integer(3, message == ASK_PACK)), (UPDATE_BATTLE, status))
