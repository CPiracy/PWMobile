"""Persist scored practice targets and protect settled matches from reconfiguration."""

import json
from sqlite3 import IntegrityError

from pwm.protocol.catalog import command_type

GUILD_LEAGUE_MEMBER = 12487

MATCH_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_battle_matches (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        start_at INTEGER NOT NULL,
        match_key TEXT NOT NULL,
        PRIMARY KEY (scene_class, scene_instance, start_at)
    )
"""
TARGET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_battle_targets (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        start_at INTEGER NOT NULL,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        server_id INTEGER NOT NULL,
        hp INTEGER NOT NULL CHECK (hp BETWEEN 0 AND 2147483647),
        PRIMARY KEY (scene_class, scene_instance, start_at, character_id, server_id)
    )
"""
UPGRADE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_battle_upgrades (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        PRIMARY KEY (scene_class, scene_instance)
    )
"""


def remember(database, match, key):
    """Keep the original match definition once combat or settlement begins."""
    database.execute(
        """
        INSERT INTO global_practice_battle_matches (scene_class, scene_instance, start_at, match_key)
        VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING
    """,
        (*match, key),
    )
    (saved,) = database.execute(
        """
        SELECT match_key FROM global_practice_battle_matches
        WHERE scene_class = ? AND scene_instance = ? AND start_at = ?
    """,
        match,
    ).fetchone()
    if saved != key:
        raise IntegrityError("Conflicting practice battle definition")


def prepare(database, scene, admission):
    """Check a configured match and import attributable legacy target HP once."""
    room = (scene.class_id, scene.instance)
    match = (*room, admission.battle.start_at)
    key = admission.battle_entry_key(scene)
    registered = database.execute(
        """
        SELECT match_key FROM global_practice_battle_matches
        WHERE scene_class = ? AND scene_instance = ? AND start_at = ?
    """,
        match,
    ).fetchone()
    if registered is not None:
        return registered[0] == key

    previous = {
        start
        for (start,) in database.execute(
            """
        SELECT start_at FROM global_practice_battle_results WHERE scene_class = ? AND scene_instance = ?
        UNION SELECT start_at FROM global_practice_battle_reward_receipts WHERE scene_class = ? AND scene_instance = ?
        UNION SELECT start_at FROM global_battle_standings WHERE scene_class = ? AND scene_instance = ?
    """,
            room * 3,
        )
    }
    upgraded = database.execute(
        """
        INSERT INTO global_practice_battle_upgrades (scene_class, scene_instance) VALUES (?, ?)
        ON CONFLICT DO NOTHING
    """,
        room,
    )
    if not upgraded.rowcount:
        return match[2] not in previous

    ordinary = {
        role_id: hp
        for role_id, hp in database.execute(
            """
        SELECT character_id, hp FROM global_combat_targets
        WHERE scene_class = ? AND scene_instance = ? AND server_id = ?
    """,
            (*room, admission.battle.score_target),
        )
    }
    if match[2] not in previous and (previous or not ordinary):
        return True

    entries = {}
    for role, entry_key in database.execute(
        """
        SELECT character_id, match_key FROM global_practice_match_entries WHERE scene_class = ?
    """,
        (scene.class_id,),
    ):
        instance, start, roles, _, _ = json.loads(entry_key)
        if roles and isinstance(roles[0], list):
            roles = roles[0] + roles[1]
        if (instance, start) == match[1:] and role in roles:
            entries.setdefault(entry_key, set()).add(role)

    if len(entries) != 1:
        if match[2] in previous or len(entries) > 1:
            remember(database, match, "")
            return False
        return True

    original, entrants = next(iter(entries.items()))
    carried = [(role, hp) for role, hp in ordinary.items() if role in entrants]
    if carried or match[2] in previous:
        remember(database, match, original)
        database.executemany(
            """
            INSERT INTO global_practice_battle_targets
                (scene_class, scene_instance, start_at, character_id, server_id, hp)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            ((*match, role, admission.battle.score_target, hp) for role, hp in carried),
        )
        return original == key
    return True


def health(database, match, role_id, target):
    """Read the participant's target HP for the selected match."""
    row = database.execute(
        """
        SELECT hp FROM global_practice_battle_targets
        WHERE scene_class = ? AND scene_instance = ? AND start_at = ? AND character_id = ? AND server_id = ?
    """,
        (*match, role_id, target),
    ).fetchone()
    return row[0] if row is not None else None


def save_health(database, match, role_id, target, hp):
    """Store the final HP after an attack in the caller's transaction."""
    saved = database.execute(
        """
        INSERT INTO global_practice_battle_targets
            (scene_class, scene_instance, start_at, character_id, server_id, hp)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT DO UPDATE SET hp = excluded.hp
    """,
        (*match, role_id, target, hp),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save practice battle target")


def member_results(database, admission, players, scorers):
    """Build Guild League rows for the admitted participants in side order.

    An objective gives a point without counting as a player kill. The practice
    match has no player deaths, rune awards or MVP selection.

    Args:
        database: Connection holding the match settlement snapshot.
        admission: Assigned roles and their corresponding armies.
        players: Admitted role IDs, excluding observers.
        scorers: Roles that completed the objective.

    Returns:
        Encoded member rows to send before the result window opens.
    """
    parameters = ", ".join("?" for _ in admission.role_ids)
    profiles = {
        row["id"]: row
        for row in database.execute(
            f"""
        SELECT c.id, c.name, g.sex, g.profession
        FROM characters AS c JOIN global_roles AS g ON g.character_id = c.id
        WHERE c.id IN ({parameters})
    """,
            admission.role_ids,
        )
    }
    rows = []
    for role_id in admission.role_ids:
        if role_id not in players or role_id not in profiles:
            continue
        army = admission.battle.armies[admission.side_index(role_id)]
        role = profiles[role_id]
        rows.append(
            command_type(GUILD_LEAGUE_MEMBER)(
                f1=role_id,
                f2=0,
                f3=0,
                f4=int(role_id in scorers),
                f5=0,
                f6=role["profession"],
                f7=role["name"],
                f8=army.id,
                f9=False,
                f10=role["sex"],
            ).SerializeToString()
        )
    return rows
