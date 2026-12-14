"""Expose the quest reward Mount Spirit in the client's Fairy collection."""

from global_missions import mission_is_turned_in
from global_wire import blob, integer, real


OPEN_FAIRY = 247
ASK_PACK = 10086
SYNC_PACK = 10397
PACK_SIZE = 12828
SET_BATTLE = 11280
UPDATE_BATTLE = 11906
MIN_LEVEL = 30
GUID = 9308
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_mount_spirit_fight (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        mission_id INTEGER NOT NULL
    )
"""


def mount_spirit():
    """Encode the level-one reward with three core and eight passive skill slots.

    The client reads every slot and the evolution record even for a newly
    acquired companion with no passive skills or evolution progress.

    Returns:
        One Fairy record with Attack and the observed starting attributes.
    """
    identity = (integer(1, GUID) + integer(2, 8) + integer(3, 8) + blob(4, b"Mount Spirit")
                + integer(5, 0) + integer(6, 1) + integer(7, 0) + real(8, 0.871))
    aptitudes = integer(9, 1479) + integer(10, 1465) + integer(11, 992) + integer(12, 1475)
    core = integer(18, 1007) + integer(18, -1) * 2 + integer(19, 1) + integer(19, 0) * 2
    passive = integer(20, -1) * 8 + integer(21, 0) * 8
    stats = integer(26, 48) + integer(36, 24) + integer(38, 2000)
    return identity + aptitudes + core + passive + stats + integer(62, 0) * 8 + integer(76, -1) + blob(81, b"")


def packets(database, role_id, mission_id, message=None, payload=b""):
    """Build collection or selection updates within the caller's transaction.

    Quest completion is the ownership record. Only the Fight choice needs
    separate persistence. Recall clears that choice without releasing the pet.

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
            database.execute("""
                INSERT INTO global_mount_spirit_fight (character_id, mission_id) VALUES (?, ?)
                ON CONFLICT(character_id) DO UPDATE SET mission_id=excluded.mission_id
            """, (role_id, mission_id))
        else:
            database.execute("DELETE FROM global_mount_spirit_fight WHERE character_id=?", (role_id,))
    else:
        if payload:
            return ()
        active = owned and database.execute("""
            SELECT 1 FROM global_mount_spirit_fight WHERE character_id=? AND mission_id=?
        """, (role_id, mission_id)).fetchone() is not None
    status = (integer(1, GUID if active else -1) + real(2, float(active))
              + integer(3, int(active)) + integer(4, 0))
    if message == SET_BATTLE:
        return ((UPDATE_BATTLE, status),)
    roster = integer(1, 0) + blob(2, mount_spirit()) if owned else b""
    return ((PACK_SIZE, integer(1, 4)), (SYNC_PACK, roster + integer(3, message == ASK_PACK)),
            (UPDATE_BATTLE, status))
