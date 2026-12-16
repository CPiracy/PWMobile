"""Expose the quest reward Mount Spirit in the client's Fairy collection."""

from sqlite3 import IntegrityError

from pwm.game.global_inventory import spend_material
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.catalog import command_type, single_values

OPEN_FAIRY = 247
ASK_PACK = 10086
SYNC_PACK = 10397
PACK_SIZE = 12828
SET_BATTLE = 11280
UPDATE_BATTLE = 11906
MIN_LEVEL = 30
GUID = 9308
NO_SPIRIT = 2**64 - 1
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


def learn(database, role_id, mission_id, payload, *, replace=False, decoded=None):
    """Spend one matching book for the first passive slot of an earned Mount Spirit.

    Args:
        database: World connection holding an immediate transaction.
        role_id: Current character.
        mission_id: Configured unlock quest.
        payload: Fairy GUID, skill ID and learning type or old and new skills.
        decoded: Optional request model from the dispatcher.
        replace: Require an existing matching passive and a Skill Remover.

    Returns:
        Changed bag slots and the refreshed roster, or None on refusal.
    """
    request = single_values(REPLACE if replace else LEARN, payload, decoded=decoded)
    if not request or request.keys() != {1, 2, 3} or request[1] != GUID:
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
    return slots, _roster(skill)


def passive_skill(database, role_id, mission_id):
    """Read the passive slot for this character and quest reward."""
    row = database.execute(
        """
        SELECT skill_id FROM global_mount_spirit_skills WHERE character_id=? AND mission_id=?
    """,
        (role_id, mission_id),
    ).fetchone()
    return row[0] if row else None


def _roster(skill, *, open_ui=False):
    """Populate the earned spirit with all passive and core slots, including vacant ones."""
    level = int(skill is not None)
    levels = [level] + [0] * 7
    roster = command_type(SYNC_PACK)(f1=[0], f3=open_ui)
    roster.f2.add(
        f1=GUID,
        f2=8,
        f3=8,
        f4="Mount Spirit",
        f5=0,
        f6=1,
        f7=0,
        f8=0.871,
        f9=1479,
        f10=1465,
        f11=992,
        f12=1475,
        f18=[1007, -1, -1],
        f19=[1, 0, 0],
        f20=[skill or -1] + [-1] * 7,
        f21=levels,
        f26=48,
        f36=24 + (BASH_PATK if skill == BASH else 0),
        f37=37 if skill == MAGIC_BURST else None,
        f38=2000,
        f39=37 if skill == SUPPORT else None,
        f46=DEXTERITY_AGI if skill == DEXTERITY else None,
        f62=levels,
        f76=-1,
        f81={},
    )
    return roster.SerializeToString()


def packets(database, role_id, mission_id, message=None, payload=b"", *, decoded=None):
    """Build collection or selection updates within the caller's transaction.

    Quest completion is the ownership record. Recall clears the Fight choice
    without releasing the pet or forgetting its skills.

    Args:
        database: World connection.
        role_id: Current character.
        mission_id: Configured unlock quest.
        message: Collection request, selection request or None for a refresh.
        payload: Decoded request body.
        decoded: Optional request model from the dispatcher.

    Returns:
        Ordered packet pairs to send after commit, empty for an invalid request.
    """
    owned = mission_is_turned_in(database, role_id, mission_id)
    if message == SET_BATTLE:
        selection = single_values(SET_BATTLE, payload, decoded=decoded)
        if not owned or selection not in ({1: GUID}, {1: NO_SPIRIT}):
            return ()
        active = selection[1] == GUID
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
    status = command_type(UPDATE_BATTLE)(
        f1=GUID if active else NO_SPIRIT, f2=float(active), f3=int(active), f4=0
    ).SerializeToString()
    if message == SET_BATTLE:
        return ((UPDATE_BATTLE, status),)
    if owned:
        roster = _roster(passive_skill(database, role_id, mission_id), open_ui=message == ASK_PACK)
    else:
        roster = command_type(SYNC_PACK)(f3=message == ASK_PACK).SerializeToString()
    size = command_type(PACK_SIZE)(f1=4).SerializeToString()
    return ((PACK_SIZE, size), (SYNC_PACK, roster), (UPDATE_BATTLE, status))
